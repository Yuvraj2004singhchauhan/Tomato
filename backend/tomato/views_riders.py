import math

from django.utils import timezone
from rest_framework.exceptions import NotAuthenticated, PermissionDenied
from rest_framework.response import Response
from rest_framework.views import APIView

from .auth import require_role
from .errors import ApiError
from .models import Offer, Order, Rider
from .ratelimit import check_rate_limit
from .serializers import offer_to_dict, order_to_dict, rider_public
from .services import accept_offer


def _own_rider(request, rider_id):
    user = require_role(request, "rider", "admin")
    rider = Rider.objects.filter(pk=rider_id).first()
    if not rider:
        raise ApiError("Rider not found.", code="not_found", http_status=404)
    if user.role != "admin" and rider.user_id != user.id:
        raise PermissionDenied("Riders can only act on their own account.")
    return rider, user


class RiderLocationView(APIView):
    def post(self, request, rider_id):
        check_rate_limit(request, "rider_location", 180)
        rider, user = _own_rider(request, rider_id)
        data = request.data if isinstance(request.data, dict) else {}
        lat_raw = data.get("lat", data.get("latitude"))
        lng_raw = data.get("lng", data.get("longitude"))
        if lat_raw is None or lng_raw is None:
            raise ApiError(
                "lat and lng are required.",
                code="validation_error",
                details=[{"field": "lat/lng", "message": "Both lat and lng are required."}],
            )
        try:
            lat = float(lat_raw)
            lng = float(lng_raw)
        except (TypeError, ValueError):
            raise ApiError(
                "lat and lng must be numbers.",
                code="validation_error",
                details=[{"field": "lat/lng", "message": "Must be numeric."}],
            )
        if not (math.isfinite(lat) and math.isfinite(lng)) or not (-90 <= lat <= 90) or not (-180 <= lng <= 180):
            raise ApiError(
                "Coordinates are out of range.",
                code="validation_error",
                details=[{"field": "lat/lng", "message": "lat must be -90..90 and lng -180..180."}],
            )
        now = timezone.now()
        # Single indexed UPDATE is the hot path for pings every 5 seconds.
        # No refresh_from_db: we already know the values we just wrote.
        Rider.objects.filter(pk=rider.id).update(lat=lat, lng=lng, last_seen=now, is_online=True)
        return Response(
            {
                "ok": True,
                "rider_id": str(rider.id),
                "lat": lat,
                "lng": lng,
                "last_seen": now.isoformat(),
                "online": True,
            }
        )


class RiderOffersView(APIView):
    def get(self, request, rider_id):
        rider, user = _own_rider(request, rider_id)
        now = timezone.now()
        # Polling this endpoint means the rider app is open. Treat it as a
        # heartbeat so a rider with a known location stays online while it
        # polls for offers, even when location pings are paused.
        if rider.lat is not None and rider.lng is not None:
            last = rider.last_seen
            if last is None or (now - last).total_seconds() > 15 or not rider.is_online:
                Rider.objects.filter(pk=rider.id).update(last_seen=now, is_online=True)
                rider.last_seen = now
                rider.is_online = True
        offers = (
            Offer.objects.filter(
                rider_id=rider.id,
                status=Offer.Status.PENDING,
                expires_at__gt=now,
                order__status=Order.Status.READY,
                order__rider__isnull=True,
            )
            .select_related("order", "order__restaurant", "order__customer")
            .order_by("created_at")
        )
        out = []
        for offer in offers:
            item = offer_to_dict(offer, now)
            order = offer.order
            item.update(
                {
                    "order_status": order.status,
                    "total": float(order.total or 0),
                    "restaurant": {
                        "id": str(order.restaurant_id),
                        "name": order.restaurant.name,
                        "lat": order.restaurant.lat,
                        "lng": order.restaurant.lng,
                    },
                    "delivery": {"lat": order.delivery_lat or order.customer.lat, "lng": order.delivery_lng or order.customer.lng},
                }
            )
            out.append(item)
        # Include rider state and server time so the rider page needs only this
        # one request per poll (no separate /api/riders/me call).
        return Response({"offers": out, "rider": rider_public(rider, now), "server_time": now.isoformat()})


class OfferAcceptView(APIView):
    def post(self, request, rider_id, offer_id):
        check_rate_limit(request, "offer_accept", 180)
        rider, user = _own_rider(request, rider_id)
        offer, order = accept_offer(rider.id, offer_id)
        order_data = order_to_dict(order)
        # Root-level order fields plus explicit `order` and `offer` keys for easy clients.
        response = dict(order_data)
        response["order"] = order_data
        response["offer"] = offer_to_dict(offer)
        return Response(response)


class RiderMeView(APIView):
    def get(self, request):
        user = require_role(request, "rider")
        rider = getattr(user, "rider", None)
        if not rider:
            raise ApiError("Rider profile not found.", code="not_found", http_status=404)
        return Response({"rider": rider_public(rider)})
