import uuid

from django.contrib.auth.models import AbstractUser
from django.db import models
from django.db.models import Q


class User(AbstractUser):
    class Role(models.TextChoices):
        CUSTOMER = "customer", "customer"
        RESTAURANT = "restaurant", "restaurant"
        RIDER = "rider", "rider"
        ADMIN = "admin", "admin"

    role = models.CharField(max_length=20, choices=Role.choices, default=Role.CUSTOMER)
    name = models.CharField(max_length=200, blank=True)

    def __str__(self):
        return f"{self.username} ({self.role})"


class Restaurant(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    owner = models.ForeignKey(User, on_delete=models.CASCADE, related_name="restaurants")
    name = models.CharField(max_length=200)
    address = models.CharField(max_length=300, blank=True)
    lat = models.FloatField()
    lng = models.FloatField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [models.Index(fields=["lat", "lng"])]


class Customer(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name="customer")
    name = models.CharField(max_length=200, blank=True)
    lat = models.FloatField(default=0.0)
    lng = models.FloatField(default=0.0)
    created_at = models.DateTimeField(auto_now_add=True)


class Rider(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name="rider")
    name = models.CharField(max_length=200, blank=True)
    capacity = models.PositiveSmallIntegerField(default=2)
    lat = models.FloatField(null=True, blank=True)
    lng = models.FloatField(null=True, blank=True)
    last_seen = models.DateTimeField(null=True, blank=True, db_index=True)
    is_online = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [
            models.Index(fields=["is_online", "last_seen"]),
            models.Index(fields=["lat", "lng"]),
        ]


class Order(models.Model):
    class Status(models.TextChoices):
        PLACED = "PLACED", "PLACED"
        ACCEPTED = "ACCEPTED", "ACCEPTED"
        READY = "READY", "READY"
        PICKED_UP = "PICKED_UP", "PICKED_UP"
        DELIVERED = "DELIVERED", "DELIVERED"
        CANCELLED = "CANCELLED", "CANCELLED"

    class PaymentStatus(models.TextChoices):
        PENDING = "pending", "pending"
        PAID = "paid", "paid"
        FAILED = "failed", "failed"
        REFUNDED = "refunded", "refunded"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    customer = models.ForeignKey(Customer, on_delete=models.PROTECT, related_name="orders")
    restaurant = models.ForeignKey(Restaurant, on_delete=models.PROTECT, related_name="orders")
    rider = models.ForeignKey(Rider, null=True, blank=True, on_delete=models.SET_NULL, related_name="orders")

    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PLACED, db_index=True)
    payment_status = models.CharField(
        max_length=20, choices=PaymentStatus.choices, default=PaymentStatus.PENDING, db_index=True
    )
    total = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    payment_amount = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    payment_id = models.CharField(max_length=200, blank=True, default="")
    items = models.JSONField(default=list, blank=True)
    notes = models.TextField(blank=True, default="")
    delivery_lat = models.FloatField(null=True, blank=True)
    delivery_lng = models.FloatField(null=True, blank=True)
    surge_multiplier = models.FloatField(default=1.0)

    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    accepted_at = models.DateTimeField(null=True, blank=True)
    ready_at = models.DateTimeField(null=True, blank=True)
    assigned_at = models.DateTimeField(null=True, blank=True)
    picked_up_at = models.DateTimeField(null=True, blank=True)
    delivered_at = models.DateTimeField(null=True, blank=True)
    cancelled_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        indexes = [
            models.Index(fields=["status", "rider"]),
            models.Index(fields=["restaurant", "status"]),
            models.Index(fields=["customer", "-created_at"]),
        ]

    @property
    def is_paid(self):
        return self.payment_status == self.PaymentStatus.PAID

    @property
    def active_rider_assignment(self):
        return self.rider_id is not None and self.status in (self.Status.READY, self.Status.PICKED_UP)


class Offer(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", "pending"
        ACCEPTED = "accepted", "accepted"
        EXPIRED = "expired", "expired"
        SUPERSEDED = "superseded", "superseded"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name="offers")
    rider = models.ForeignKey(Rider, on_delete=models.CASCADE, related_name="offers")
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PENDING)
    expires_at = models.DateTimeField(db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    responded_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["order"], condition=Q(status="pending"), name="one_pending_offer_per_order"
            )
        ]
        indexes = [
            models.Index(fields=["rider", "status", "expires_at"]),
            models.Index(fields=["order", "status"]),
        ]


class IdempotencyRecord(models.Model):
    customer = models.ForeignKey(Customer, on_delete=models.CASCADE, related_name="idempotency_records")
    key = models.CharField(max_length=255)
    request_hash = models.CharField(max_length=64)
    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name="idempotency_records")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["customer", "key"], name="unique_customer_idem_key")]


class PaymentEvent(models.Model):
    id = models.CharField(max_length=200, primary_key=True)
    type = models.CharField(max_length=100)
    order = models.ForeignKey(Order, null=True, blank=True, on_delete=models.SET_NULL, related_name="payment_events")
    status = models.CharField(max_length=50, default="processed")
    payload = models.JSONField(default=dict)
    received_at = models.DateTimeField(auto_now_add=True)


class DispatchJob(models.Model):
    class Kind(models.TextChoices):
        DISPATCH_ORDER = "dispatch_order", "dispatch_order"

    class Status(models.TextChoices):
        QUEUED = "queued", "queued"
        PROCESSING = "processing", "processing"
        DONE = "done", "done"

    id = models.BigAutoField(primary_key=True)
    kind = models.CharField(max_length=50, choices=Kind.choices)
    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name="jobs", null=True, blank=True)
    run_after = models.DateTimeField(db_index=True)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.QUEUED, db_index=True)
    attempts = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        indexes = [models.Index(fields=["status", "run_after"])]


class SupportLog(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(User, null=True, on_delete=models.SET_NULL, related_name="support_logs")
    order = models.ForeignKey(Order, null=True, blank=True, on_delete=models.SET_NULL, related_name="support_logs")
    question = models.TextField()
    answer = models.TextField()
    intent = models.CharField(max_length=50, blank=True)
    tool_calls = models.JSONField(default=list)
    created_at = models.DateTimeField(auto_now_add=True)


class DelayClassification(models.Model):
    order = models.OneToOneField(Order, on_delete=models.CASCADE, related_name="delay_classification")
    primary_reason = models.CharField(max_length=60)
    reasons = models.JSONField(default=list)
    is_late = models.BooleanField(default=False)
    delay_minutes = models.FloatField(default=0.0)
    computed_at = models.DateTimeField(auto_now=True)
