import random
import uuid

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from rest_framework import permissions
from rest_framework.response import Response
from rest_framework.views import APIView

from .auth import create_token
from .errors import ApiError
from .models import Customer, DispatchJob, Offer, Order, Restaurant, Rider
from .serializers import order_to_dict
from .services import process_payment_event

User = get_user_model()


def _jitter(lat, lng, meters_lat=0.012, meters_lng=0.012):
    return (
        lat + random.uniform(-meters_lat, meters_lat),
        lng + random.uniform(-meters_lng, meters_lng),
    )


class EvalActorsView(APIView):
    """Test-only actor factory. Enabled with ENABLE_EVAL=true."""

    authentication_classes = []
    permission_classes = [permissions.AllowAny]

    def post(self, request):
        if not settings.ENABLE_EVAL:
            raise ApiError("Eval hooks are disabled on this deployment.", code="not_found", http_status=404)
        data = request.data if isinstance(request.data, dict) else {}
        near = data.get("near") if isinstance(data.get("near"), dict) else {}
        try:
            base_lat = float(near.get("lat"))
            base_lng = float(near.get("lng"))
        except (TypeError, ValueError):
            raise ApiError(
                "near.lat and near.lng are required numbers.",
                code="validation_error",
                details=[{"field": "near", "message": "Provide near: {lat, lng}."}],
            )
        if not (-90 <= base_lat <= 90) or not (-180 <= base_lng <= 180):
            raise ApiError("near coordinates are out of range.", code="validation_error")

        def _count(name, maximum=1000):
            try:
                value = int(data.get(name, 0))
            except (TypeError, ValueError):
                raise ApiError(f"{name} must be an integer.", code="validation_error")
            if value < 0 or value > maximum:
                raise ApiError(f"{name} must be between 0 and {maximum}.", code="validation_error")
            return value

        n_riders = _count("riders", 600)
        n_restaurants = _count("restaurants", 600)
        n_customers = _count("customers", 1000)
        try:
            capacity = int(data.get("rider_capacity", 2))
        except (TypeError, ValueError):
            raise ApiError("rider_capacity must be an integer.", code="validation_error")
        if not (1 <= capacity <= 10):
            raise ApiError("rider_capacity must be between 1 and 10.", code="validation_error")

        now = timezone.now()
        stamp = uuid.uuid4().hex[:12]
        out = {"riders": [], "restaurants": [], "customers": []}

        with transaction.atomic():
            # Isolate scenarios: stale eval orders from earlier test batches must not compete for new riders.
            now_cleanup = now
            stale_orders = Order.objects.filter(
                Q(customer__user__username__startswith="eval-")
                | Q(restaurant__owner__username__startswith="eval-")
            ).exclude(status__in=[Order.Status.DELIVERED, Order.Status.CANCELLED])
            stale_ids = list(stale_orders.values_list("id", flat=True))
            if stale_ids:
                Offer.objects.filter(order_id__in=stale_ids, status=Offer.Status.PENDING).update(
                    status=Offer.Status.SUPERSEDED, responded_at=now_cleanup
                )
                Order.objects.filter(id__in=stale_ids).update(
                    status=Order.Status.CANCELLED, cancelled_at=now_cleanup
                )
                DispatchJob.objects.filter(order_id__in=stale_ids, status=DispatchJob.Status.QUEUED).update(
                    status=DispatchJob.Status.DONE, updated_at=now_cleanup
                )
            # Riders from an earlier eval batch stop receiving offers until they ping again.
            if n_riders > 0:
                Rider.objects.filter(user__username__startswith="eval-rider-", is_online=True).update(is_online=False)
            rider_users = []
            rider_objs = []
            for i in range(n_riders):
                username = f"eval-rider-{stamp}-{i}-{uuid.uuid4().hex[:6]}@tomato.local"
                user = User(username=username, email=username, role="rider", name=f"Eval Rider {i}")
                user.password = "!"
                user.save()
                lat, lng = _jitter(base_lat, base_lng, 0.018, 0.018)
                rider = Rider(
                    id=uuid.uuid4(),
                    user=user,
                    name=f"Eval Rider {i}",
                    capacity=capacity,
                    lat=lat,
                    lng=lng,
                    last_seen=now,
                    is_online=True,
                )
                rider_users.append(user)
                rider_objs.append(rider)
            Rider.objects.bulk_create(rider_objs)
            for user, rider in zip(rider_users, rider_objs):
                out["riders"].append({"id": str(rider.id), "token": create_token(user, actor_id=rider.id), "capacity": capacity})

            rest_objs = []
            rest_users = []
            for i in range(n_restaurants):
                username = f"eval-rest-{stamp}-{i}-{uuid.uuid4().hex[:6]}@tomato.local"
                user = User(username=username, email=username, role="restaurant", name=f"Eval Restaurant {i}")
                user.password = "!"
                user.save()
                lat, lng = _jitter(base_lat, base_lng, 0.01, 0.01)
                rest = Restaurant(
                    id=uuid.uuid4(), owner=user, name=f"Eval Restaurant {i}", lat=lat, lng=lng, address="Eval Street"
                )
                rest_users.append(user)
                rest_objs.append(rest)
            Restaurant.objects.bulk_create(rest_objs)
            for user, rest in zip(rest_users, rest_objs):
                out["restaurants"].append({"id": str(rest.id), "token": create_token(user, actor_id=rest.id)})

            cust_objs = []
            cust_users = []
            for i in range(n_customers):
                username = f"eval-cust-{stamp}-{i}-{uuid.uuid4().hex[:6]}@tomato.local"
                user = User(username=username, email=username, role="customer", name=f"Eval Customer {i}")
                user.password = "!"
                user.save()
                lat, lng = _jitter(base_lat, base_lng, 0.01, 0.01)
                cust = Customer(id=uuid.uuid4(), user=user, name=f"Eval Customer {i}", lat=lat, lng=lng)
                cust_users.append(user)
                cust_objs.append(cust)
            Customer.objects.bulk_create(cust_objs)
            for user, cust in zip(cust_users, cust_objs):
                out["customers"].append({"id": str(cust.id), "token": create_token(user, actor_id=cust.id)})

        return Response(out)


class EvalPayView(APIView):
    """Demo helper: mark an order paid through the same idempotent payment service.

    Only available when ENABLE_EVAL=true. Real clients use the signed webhook.
    """

    authentication_classes = []
    permission_classes = [permissions.AllowAny]

    def post(self, request):
        if not settings.ENABLE_EVAL:
            raise ApiError("Eval hooks are disabled on this deployment.", code="not_found", http_status=404)
        data = request.data if isinstance(request.data, dict) else {}
        order_id = data.get("order_id")
        order = Order.objects.select_related("restaurant", "customer", "rider").filter(pk=order_id).first()
        if not order:
            raise ApiError("Order not found.", code="not_found", http_status=404)
        event_id = f"evt-eval-{uuid.uuid4().hex}"
        payload = {
            "id": event_id,
            "type": "payment.succeeded",
            "data": {"order_id": str(order.id), "amount": float(order.total or 0)},
        }
        result = process_payment_event(event_id, "payment.succeeded", payload["data"], payload)
        order = result.get("order") or order
        return Response({"paid": True, "duplicate": result["duplicate"], "order": order_to_dict(order)})
