import json
import time

from django.db import close_old_connections
from django.db.models import Q
from django.http import StreamingHttpResponse
from django.utils import timezone
from rest_framework import status
from rest_framework.exceptions import NotAuthenticated, PermissionDenied
from rest_framework.renderers import JSONRenderer
from rest_framework.response import Response
from rest_framework.views import APIView

from .auth import require_role
from .errors import ApiError
from .models import Offer, Order, Restaurant
from .ratelimit import check_rate_limit
from .serializers import order_to_dict, restaurant_public
from .services import create_order, transition_order
from .tracking import can_view_order, track_snapshot


def _fetch_order(order_id):
    return (
        Order.objects.select_related("restaurant", "customer", "rider", "restaurant__owner")
        .filter(pk=order_id)
        .first()
    )


def _validate_order_body(data):
    if not isinstance(data, dict):
        raise ApiError("Request body must be a JSON object.", code="validation_error")
    if data.get("restaurant_id") in (None, ""):
        raise ApiError(
            "restaurant_id is required.",
            code="validation_error",
            details=[{"field": "restaurant_id", "message": "This field is required."}],
        )
    if "total" in data and data["total"] is not None:
        try:
            total = float(data["total"])
            if total < 0 or total != total or total in (float("inf"), float("-inf")):
                raise ValueError
        except (TypeError, ValueError):
            raise ApiError(
                "total must be a non-negative number.",
                code="validation_error",
                details=[{"field": "total", "message": "Must be a non-negative number."}],
            )
    if "items" in data and data["items"] is not None and not isinstance(data["items"], list):
        raise ApiError(
            "items must be a list.",
            code="validation_error",
            details=[{"field": "items", "message": "Must be a list."}],
        )
    for lat_key, lng_key in (("delivery_lat", "delivery_lng"),):
        if data.get(lat_key) is not None or data.get(lng_key) is not None:
            try:
                lat = float(data.get(lat_key))
                lng = float(data.get(lng_key))
            except (TypeError, ValueError):
                raise ApiError(
                    "delivery_lat and delivery_lng must be numbers.",
                    code="validation_error",
                )
            if not (-90 <= lat <= 90) or not (-180 <= lng <= 180):
                raise ApiError("Delivery coordinates are out of range.", code="validation_error")


class RestaurantsView(APIView):
    """Public list of restaurants so clients can place orders."""

    authentication_classes = []

    def get(self, request):
        rows = Restaurant.objects.order_by("-created_at")[:100]
        return Response({"restaurants": [restaurant_public(r) for r in rows]})


class OrdersView(APIView):
    def get(self, request):
        if request.user is None:
            raise NotAuthenticated("Authentication is required.")
        user = request.user
        qs = Order.objects.select_related("restaurant", "customer", "rider").order_by("-created_at")
        if user.role == "customer":
            qs = qs.filter(customer__user=user)
        elif user.role == "restaurant":
            qs = qs.filter(restaurant__owner=user)
        elif user.role == "rider":
            # Assigned orders plus orders with a live offer for this rider, so
            # the rider sees the order while it is offered.
            rider = getattr(user, "rider", None)
            if rider is None:
                qs = qs.none()
            else:
                offered_ids = Offer.objects.filter(
                    rider_id=rider.id,
                    status=Offer.Status.PENDING,
                    expires_at__gt=timezone.now(),
                ).values("order_id")
                qs = qs.filter(Q(rider_id=rider.id) | Q(id__in=offered_ids))
        elif user.role != "admin":
            qs = qs.none()
        return Response({"orders": [order_to_dict(o) for o in qs[:100]]})

    def post(self, request):
        check_rate_limit(request, "orders_create", 600)
        user = require_role(request, "customer")
        data = request.data
        _validate_order_body(data)
        idem_key = request.headers.get("Idempotency-Key") or request.META.get("HTTP_IDEMPOTENCY_KEY")
        order, replay = create_order(user.customer, data, idem_key)
        response = Response(order_to_dict(order), status=status.HTTP_200_OK if replay else status.HTTP_201_CREATED)
        response["Idempotent-Replayed"] = "true" if replay else "false"
        return response


class OrderDetailView(APIView):
    def get(self, request, order_id):
        if request.user is None:
            raise NotAuthenticated("Authentication is required.")
        order = _fetch_order(order_id)
        if not order:
            raise ApiError("Order not found.", code="not_found", http_status=404)
        if not can_view_order(request.user, order):
            raise PermissionDenied("You do not have access to this order.")
        return Response(order_to_dict(order))


class OrderStatusView(APIView):
    def post(self, request, order_id):
        check_rate_limit(request, "orders_status", 300)
        if request.user is None:
            raise NotAuthenticated("Authentication is required.")
        data = request.data if isinstance(request.data, dict) else {}
        new_status = data.get("status")
        order = transition_order(order_id, new_status, request.user)
        return Response(order_to_dict(order))


def _sse_stream(order_id):
    last_signature = None
    last_write = time.monotonic()
    try:
        while True:
            close_old_connections()
            order = (
                Order.objects.select_related("restaurant", "customer", "rider")
                .filter(pk=order_id)
                .first()
            )
            if order is None:
                break
            snapshot = track_snapshot(order)
            # Compare only meaningful fields: wall-clock fields change every poll.
            signature = json.dumps(
                {
                    "status": snapshot["status"],
                    "payment_status": snapshot["payment_status"],
                    "total": snapshot["total"],
                    "rider_id": snapshot["rider_id"],
                    "rider_location": snapshot["rider_location"],
                    "eta_seconds": snapshot["eta_seconds"],
                    "eta_basis": snapshot["eta_basis"],
                },
                sort_keys=True,
                separators=(",", ":"),
                default=str,
            )
            if signature != last_signature:
                payload = json.dumps(snapshot, separators=(",", ":"), default=str)
                yield f"data: {payload}\n\n"
                last_signature = signature
                last_write = time.monotonic()
            elif time.monotonic() - last_write >= 10:
                yield ": ping\n\n"
                last_write = time.monotonic()
            if order.status in (Order.Status.DELIVERED, Order.Status.CANCELLED):
                yield "event: done\ndata: {\"done\":true}\n\n"
                break
            # 1s is fast enough for map updates and halves DB queries and worker load.
            time.sleep(1.0)
    except GeneratorExit:
        return
    except Exception:
        # Client disconnected or stream aborted; end quietly.
        return


class OrderTrackView(APIView):
    """Server-Sent Events stream with live rider position and ETA.

    EventSource clients pass ?token=<jwt>; API clients may send Authorization: Bearer.
    Each default `data:` event is a JSON snapshot: status, rider_location, eta_seconds, eta_minutes...
    """

    def perform_content_negotiation(self, request, force=False):
        # EventSource sends Accept: text/event-stream; skip DRF JSON negotiation and stream directly.
        return JSONRenderer(), "application/json"

    def get(self, request, order_id):
        if request.user is None:
            raise NotAuthenticated("Authentication is required.")
        order = _fetch_order(order_id)
        if not order:
            raise ApiError("Order not found.", code="not_found", http_status=404)
        if not can_view_order(request.user, order):
            raise PermissionDenied("You do not have access to this order.")
        response = StreamingHttpResponse(_sse_stream(order.id), content_type="text/event-stream")
        response["Cache-Control"] = "no-cache, no-transform"
        response["X-Accel-Buffering"] = "no"
        return response
