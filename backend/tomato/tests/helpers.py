import uuid

from django.contrib.auth import get_user_model
from django.utils import timezone

from tomato.models import Customer, Order, Restaurant, Rider

User = get_user_model()


def make_customer(name="Cust", lat=12.97, lng=77.59):
    username = f"{name}-{uuid.uuid4().hex[:8]}@test.local"
    user = User(username=username, email=username, role="customer", name=name)
    user.password = "!"
    user.save()
    customer = Customer.objects.create(user=user, name=name, lat=lat, lng=lng)
    return user, customer


def make_restaurant(lat=12.97, lng=77.59):
    username = f"rest-{uuid.uuid4().hex[:8]}@test.local"
    user = User(username=username, email=username, role="restaurant", name="Rest")
    user.password = "!"
    user.save()
    restaurant = Restaurant.objects.create(owner=user, name="Test Restaurant", lat=lat, lng=lng)
    return user, restaurant


def make_rider(lat=12.97, lng=77.59, capacity=2, online=True, last_seen=None):
    username = f"rider-{uuid.uuid4().hex[:8]}@test.local"
    user = User(username=username, email=username, role="rider", name="Rider")
    user.password = "!"
    user.save()
    rider = Rider.objects.create(
        user=user,
        name="Rider",
        capacity=capacity,
        lat=lat,
        lng=lng,
        last_seen=last_seen or timezone.now(),
        is_online=online,
    )
    return user, rider


def make_ready_order(customer, restaurant, total="20.00"):
    now = timezone.now()
    return Order.objects.create(
        customer=customer,
        restaurant=restaurant,
        status=Order.Status.READY,
        payment_status=Order.PaymentStatus.PAID,
        total=total,
        accepted_at=now,
        ready_at=now,
        delivery_lat=customer.lat,
        delivery_lng=customer.lng,
    )
