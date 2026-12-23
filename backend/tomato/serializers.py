from django.conf import settings
from django.utils import timezone

from .geo import estimate_eta, rider_is_online


def iso(value):
    return value.isoformat() if value else None


def rider_public(rider, now=None):
    if not rider:
        return None
    now = now or timezone.now()
    return {
        "id": str(rider.id),
        "name": rider.name,
        "lat": rider.lat,
        "lng": rider.lng,
        "last_seen": iso(rider.last_seen),
        "online": rider_is_online(rider, now),
        "capacity": rider.capacity,
    }


def restaurant_public(restaurant):
    return {
        "id": str(restaurant.id),
        "name": restaurant.name,
        "address": restaurant.address,
        "lat": restaurant.lat,
        "lng": restaurant.lng,
    }


def customer_public(customer):
    return {
        "id": str(customer.id),
        "name": customer.name,
        "lat": customer.lat,
        "lng": customer.lng,
    }


def order_to_dict(order, include_tracking=True):
    now = timezone.now()
    data = {
        "id": str(order.id),
        "status": order.status,
        "total": float(order.total or 0),
        "payment_status": order.payment_status,
        "payment_amount": float(order.payment_amount) if order.payment_amount is not None else None,
        "customer_id": str(order.customer_id),
        "restaurant_id": str(order.restaurant_id),
        "rider_id": str(order.rider_id) if order.rider_id else None,
        "items": order.items,
        "notes": order.notes,
        "delivery_lat": order.delivery_lat,
        "delivery_lng": order.delivery_lng,
        "surge_multiplier": order.surge_multiplier,
        "created_at": iso(order.created_at),
        "accepted_at": iso(order.accepted_at),
        "ready_at": iso(order.ready_at),
        "assigned_at": iso(order.assigned_at),
        "picked_up_at": iso(order.picked_up_at),
        "delivered_at": iso(order.delivered_at),
        "cancelled_at": iso(order.cancelled_at),
        "restaurant": restaurant_public(order.restaurant),
        "customer": customer_public(order.customer),
    }
    rider = order.rider
    data["rider"] = rider_public(rider, now) if rider else None
    if include_tracking:
        eta = estimate_eta(order, rider, now)
        data["eta_seconds"] = eta["eta_seconds"]
        data["eta_minutes"] = eta["eta_minutes"]
        data["eta_at"] = eta["eta_at"]
        data["eta"] = eta
        if rider and rider.lat is not None:
            data["rider_location"] = {
                "lat": rider.lat,
                "lng": rider.lng,
                "last_seen": iso(rider.last_seen),
            }
        else:
            data["rider_location"] = None
    return data


def offer_to_dict(offer, now=None):
    now = now or timezone.now()
    remaining = max(0, int((offer.expires_at - now).total_seconds()))
    return {
        "offer_id": str(offer.id),
        "order_id": str(offer.order_id),
        "rider_id": str(offer.rider_id),
        "status": offer.status,
        "expires_at": iso(offer.expires_at),
        "expires_in_seconds": remaining,
        "offer_timeout_seconds": settings.OFFER_TIMEOUT_SECONDS,
    }


def user_to_dict(user):
    data = {
        "id": user.id,
        "email": user.email or user.username,
        "username": user.username,
        "name": user.name,
        "role": user.role,
    }
    if user.role == "customer" and hasattr(user, "customer"):
        data["customer_id"] = str(user.customer.id)
    elif user.role == "rider" and hasattr(user, "rider"):
        data["rider_id"] = str(user.rider.id)
        data["capacity"] = user.rider.capacity
    return data
