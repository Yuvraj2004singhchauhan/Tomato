import datetime as dt
import math

from django.conf import settings
from django.utils import timezone

EARTH_RADIUS_M = 6371000.0


def haversine_m(lat1, lng1, lat2, lng2):
    if None in (lat1, lng1, lat2, lng2):
        return None
    p1 = math.radians(float(lat1))
    p2 = math.radians(float(lat2))
    dp = p2 - p1
    dl = math.radians(float(lng2) - float(lng1))
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * EARTH_RADIUS_M * math.asin(min(1.0, math.sqrt(a)))


def bounding_box(lat, lng, radius_m):
    dlat = radius_m / 111320.0
    denom = max(0.01, math.cos(math.radians(float(lat))))
    dlng = radius_m / (111320.0 * denom)
    return (float(lat) - dlat, float(lat) + dlat, float(lng) - dlng, float(lng) + dlng)


def destination_of(order):
    if order.delivery_lat is not None and order.delivery_lng is not None:
        return order.delivery_lat, order.delivery_lng
    customer = order.customer
    return customer.lat, customer.lng


def rider_is_online(rider, now=None):
    if not rider or rider.last_seen is None or rider.lat is None or rider.lng is None:
        return False
    now = now or timezone.now()
    age = (now - rider.last_seen).total_seconds()
    return age <= settings.RIDER_OFFLINE_SECONDS and rider.is_online


def estimate_eta(order, rider=None, now=None):
    """Return an ETA based on real coordinates.

    The ETA updates every time the rider pings because the distance from the
    current rider position to the next stop is recomputed.
    """
    now = now or timezone.now()
    speed = settings.RIDER_SPEED_MPS
    dest_lat, dest_lng = destination_of(order)
    rest_lat, rest_lng = order.restaurant.lat, order.restaurant.lng
    if order.status in (order.Status.DELIVERED, order.Status.CANCELLED):
        return {
            "eta_seconds": 0,
            "eta_minutes": 0.0,
            "eta_at": None,
            "distance_m": 0.0,
            "basis": "terminal",
        }

    rider = rider or order.rider
    r_lat = getattr(rider, "lat", None) if rider else None
    r_lng = getattr(rider, "lng", None) if rider else None

    if rider and r_lat is not None and r_lng is not None and order.rider_id == rider.id:
        if order.status == order.Status.PICKED_UP:
            dist = haversine_m(r_lat, r_lng, dest_lat, dest_lng) or 0.0
            seconds = dist / speed + 45
            basis = "rider_to_customer"
        else:
            # Rider is assigned; first collect at the restaurant, then deliver.
            to_rest = haversine_m(r_lat, r_lng, rest_lat, rest_lng) or 0.0
            to_dest = haversine_m(rest_lat, rest_lng, dest_lat, dest_lng) or 0.0
            dist = to_rest + to_dest
            seconds = dist / speed + 90
            basis = "rider_to_restaurant_to_customer"
    else:
        pick_deliver = haversine_m(rest_lat, rest_lng, dest_lat, dest_lng) or 0.0
        dist = pick_deliver
        if order.status in (order.Status.PLACED, order.Status.ACCEPTED):
            seconds = pick_deliver / speed + 300
            basis = "prep_plus_delivery_estimate"
        else:
            seconds = pick_deliver / speed + 120
            basis = "delivery_estimate"

    seconds = int(max(30, round(seconds)))
    eta_at = now + dt.timedelta(seconds=seconds)
    return {
        "eta_seconds": seconds,
        "eta_minutes": round(seconds / 60.0, 1),
        "eta_at": eta_at.isoformat(),
        "distance_m": round(dist, 1),
        "basis": basis,
    }
