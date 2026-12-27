from django.utils import timezone

from .geo import destination_of, estimate_eta
from .serializers import iso, restaurant_public, rider_public


def can_view_order(user, order):
    if user is None or not getattr(user, "is_authenticated", False):
        return False
    if user.role == "admin" or user.is_superuser:
        return True
    if user.role == "customer" and order.customer.user_id == user.id:
        return True
    if user.role == "restaurant" and order.restaurant.owner_id == user.id:
        return True
    if user.role == "rider":
        rider = getattr(user, "rider", None)
        if rider is None:
            return False
        if order.rider_id is not None and rider.id == order.rider_id:
            return True
        # A rider with a live offer for this order can view it too.
        from .models import Offer

        return Offer.objects.filter(
            order=order,
            rider=rider,
            status=Offer.Status.PENDING,
            expires_at__gt=timezone.now(),
        ).exists()
    return False


def track_snapshot(order, now=None):
    now = now or timezone.now()
    rider = order.rider
    eta = estimate_eta(order, rider, now)
    dest_lat, dest_lng = destination_of(order)
    rider_data = rider_public(rider, now) if rider else None
    loc = None
    if rider and rider.lat is not None and rider.lng is not None:
        loc = {"lat": rider.lat, "lng": rider.lng, "last_seen": iso(rider.last_seen)}
    return {
        "event": "order_update",
        "order_id": str(order.id),
        "status": order.status,
        "payment_status": order.payment_status,
        "total": float(order.total or 0),
        "rider_id": str(order.rider_id) if order.rider_id else None,
        "rider": rider_data,
        "rider_location": loc,
        "eta_seconds": eta["eta_seconds"],
        "eta_minutes": eta["eta_minutes"],
        "eta_at": eta["eta_at"],
        "eta_basis": eta["basis"],
        "restaurant": restaurant_public(order.restaurant),
        "destination": {"lat": dest_lat, "lng": dest_lng},
        "timestamp": now.isoformat(),
    }
