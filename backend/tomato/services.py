import hashlib
import json
import logging
from datetime import timedelta
from decimal import Decimal, InvalidOperation

from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone

from .dispatch import enqueue_dispatch
from .errors import ApiError
from .geo import rider_is_online
from .models import (
    Customer,
    DispatchJob,
    IdempotencyRecord,
    Offer,
    Order,
    PaymentEvent,
    Restaurant,
    Rider,
)

logger = logging.getLogger("tomato.services")

ALLOWED_TRANSITIONS = {
    Order.Status.PLACED: {Order.Status.ACCEPTED, Order.Status.CANCELLED},
    Order.Status.ACCEPTED: {Order.Status.READY, Order.Status.CANCELLED},
    Order.Status.READY: {Order.Status.PICKED_UP, Order.Status.CANCELLED},
    Order.Status.PICKED_UP: {Order.Status.DELIVERED, Order.Status.CANCELLED},
    Order.Status.DELIVERED: set(),
    Order.Status.CANCELLED: set(),
}


def _to_money(value, default="0.00"):
    try:
        d = Decimal(str(value))
        if d.is_nan() or d.is_infinite():
            raise InvalidOperation
        return d.quantize(Decimal("0.01"))
    except (InvalidOperation, TypeError, ValueError):
        return Decimal(default)


def compute_total(data):
    if "total" in data and data["total"] is not None:
        return _to_money(data["total"])
    if "amount" in data and data["amount"] is not None:
        return _to_money(data["amount"])
    items = data.get("items") or []
    total = Decimal("0.00")
    if isinstance(items, list):
        for item in items:
            if not isinstance(item, dict):
                continue
            price = item.get("price", item.get("unit_price", item.get("amount", 0)))
            qty = item.get("quantity", item.get("qty", item.get("count", 1)))
            try:
                total += _to_money(price) * int(qty or 1)
            except (TypeError, ValueError):
                continue
    return total.quantize(Decimal("0.01"))


def request_hash(data):
    canonical = json.dumps(data, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def create_order(customer, body, idempotency_key):
    if not idempotency_key or not str(idempotency_key).strip():
        raise ApiError("Idempotency-Key header is required.", code="idempotency_key_required", http_status=400)
    key = str(idempotency_key).strip()[:255]
    digest = request_hash(body)

    restaurant_raw = body.get("restaurant_id")
    restaurant = None
    if restaurant_raw is not None:
        try:
            restaurant = Restaurant.objects.filter(pk=restaurant_raw).first()
        except Exception:
            restaurant = None
    if restaurant is None:
        raise ApiError("restaurant_id is invalid or does not exist.", code="validation_error", http_status=400,
                       details=[{"field": "restaurant_id", "message": "Provide an existing restaurant id."}])

    existing = IdempotencyRecord.objects.filter(customer=customer, key=key).first()
    if existing:
        if existing.request_hash != digest:
            raise ApiError(
                "This Idempotency-Key was already used with a different request body.",
                code="idempotency_conflict",
                http_status=409,
            )
        return Order.objects.select_related("restaurant", "customer", "rider").get(pk=existing.order_id), True

    total = compute_total(body)
    delivery_lat = body.get("delivery_lat", body.get("dropoff_lat"))
    delivery_lng = body.get("delivery_lng", body.get("dropoff_lng"))
    try:
        delivery_lat = float(delivery_lat) if delivery_lat is not None else None
        delivery_lng = float(delivery_lng) if delivery_lng is not None else None
    except (TypeError, ValueError):
        delivery_lat = delivery_lng = None

    items = body.get("items")
    if not isinstance(items, list):
        items = []

    try:
        with transaction.atomic():
            order = Order.objects.create(
                customer=customer,
                restaurant=restaurant,
                status=Order.Status.PLACED,
                payment_status=Order.PaymentStatus.PENDING,
                total=total,
                items=items,
                notes=str(body.get("notes", "") or ""),
                delivery_lat=delivery_lat,
                delivery_lng=delivery_lng,
            )
            IdempotencyRecord.objects.create(customer=customer, key=key, request_hash=digest, order=order)
    except IntegrityError:
        # Concurrent retry with the same key: the unique constraint decides the winner.
        record = IdempotencyRecord.objects.filter(customer=customer, key=key).first()
        if not record:
            raise ApiError("Could not create order.", code="conflict", http_status=409)
        if record.request_hash != digest:
            raise ApiError(
                "This Idempotency-Key was already used with a different request body.",
                code="idempotency_conflict",
                http_status=409,
            )
        return Order.objects.select_related("restaurant", "customer", "rider").get(pk=record.order_id), True

    order = Order.objects.select_related("restaurant", "customer", "rider").get(pk=order.pk)
    return order, False


def transition_order(order_id, new_status, user):
    if not new_status or not isinstance(new_status, str):
        raise ApiError("status is required.", code="validation_error", http_status=400)
    new_status = new_status.strip().upper()
    valid = {choice for choice, _ in Order.Status.choices}
    if new_status not in valid:
        raise ApiError(
            f"Unknown status '{new_status}'.",
            code="validation_error",
            http_status=400,
            details={"allowed": sorted(valid)},
        )

    with transaction.atomic():
        # Do not select_related a nullable FK (rider) with FOR UPDATE: PostgreSQL rejects outer joins.
        order = Order.objects.select_for_update().filter(pk=order_id).first()
        if not order:
            raise ApiError("Order not found.", code="not_found", http_status=404)

        current = order.status
        allowed = ALLOWED_TRANSITIONS.get(current, set())
        if new_status not in allowed:
            raise ApiError(
                f"Illegal transition from {current} to {new_status}.",
                code="illegal_transition",
                http_status=409,
                details={"from": current, "to": new_status, "allowed": sorted(allowed)},
            )

        is_admin = user.role == "admin" or user.is_superuser
        is_restaurant_owner = user.role == "restaurant" and order.restaurant.owner_id == user.id
        is_customer = user.role == "customer" and order.customer.user_id == user.id
        is_assigned_rider = (
            user.role == "rider"
            and order.rider_id is not None
            and getattr(getattr(user, "rider", None), "id", None) == order.rider_id
        )

        now = timezone.now()
        update_fields = ["status"]
        enqueue_after = False

        if new_status in (Order.Status.ACCEPTED, Order.Status.READY):
            if not (is_admin or is_restaurant_owner):
                raise ApiError(
                    "Only the restaurant that owns this order can accept or mark it ready.",
                    code="forbidden",
                    http_status=403,
                )
            if order.payment_status != Order.PaymentStatus.PAID:
                raise ApiError(
                    "The order cannot be accepted before payment succeeds.",
                    code="payment_required",
                    http_status=409,
                    details={"payment_status": order.payment_status},
                )
            if new_status == Order.Status.ACCEPTED:
                order.accepted_at = now
                update_fields.append("accepted_at")
            else:
                order.ready_at = now
                update_fields.append("ready_at")
                enqueue_after = True

        elif new_status in (Order.Status.PICKED_UP, Order.Status.DELIVERED):
            if not (is_admin or is_assigned_rider):
                raise ApiError(
                    "Only the assigned rider can pick up or deliver this order.",
                    code="forbidden",
                    http_status=403,
                )
            if order.rider_id is None:
                raise ApiError(
                    "No rider is assigned to this order.",
                    code="no_rider_assigned",
                    http_status=409,
                )
            if new_status == Order.Status.PICKED_UP:
                order.picked_up_at = now
                update_fields.append("picked_up_at")
                # Any leftover pending offer for this order is no longer valid.
                Offer.objects.filter(order=order, status=Offer.Status.PENDING).update(
                    status=Offer.Status.SUPERSEDED, responded_at=now
                )
            else:
                order.delivered_at = now
                update_fields.append("delivered_at")

        elif new_status == Order.Status.CANCELLED:
            allowed_cancel = False
            reason = "You cannot cancel this order in its current state."
            if is_admin:
                allowed_cancel = True
            elif is_restaurant_owner and current in (
                Order.Status.PLACED,
                Order.Status.ACCEPTED,
                Order.Status.READY,
            ):
                allowed_cancel = True
            elif is_customer and current in (Order.Status.PLACED, Order.Status.ACCEPTED) and order.rider_id is None:
                allowed_cancel = True
            else:
                reason = "This order can no longer be cancelled by your role."
            if not allowed_cancel:
                raise ApiError(reason, code="cancellation_not_allowed", http_status=409)
            order.cancelled_at = now
            update_fields.append("cancelled_at")
            Offer.objects.filter(order=order, status=Offer.Status.PENDING).update(
                status=Offer.Status.SUPERSEDED, responded_at=now
            )
            # Stop any queued dispatch jobs for this order.
            DispatchJob.objects.filter(order=order, status=DispatchJob.Status.QUEUED).update(
                status=DispatchJob.Status.DONE, updated_at=now
            )

        order.status = new_status
        order.save(update_fields=update_fields)
        if enqueue_after:
            transaction.on_commit(lambda oid=order.id: enqueue_dispatch(oid))

    return Order.objects.select_related("restaurant", "customer", "rider").get(pk=order_id)


def accept_offer(rider_id, offer_id):
    """Atomically accept an offer.

    Order of locks: rider -> offer -> order. This serializes capacity checks for
    one rider and guarantee that only one rider can win an order. The pending
    offer row is locked and re-checked so a late accept after the 30s timeout
    can never succeed, even if it races the expiry worker.
    """
    now = timezone.now()
    with transaction.atomic():
        rider = Rider.objects.select_for_update().filter(pk=rider_id).first()
        if not rider:
            raise ApiError("Rider not found.", code="not_found", http_status=404)

        offer = Offer.objects.select_for_update().filter(pk=offer_id, rider_id=rider.id).first()
        if not offer:
            raise ApiError("Offer not found for this rider.", code="not_found", http_status=404)

        order = Order.objects.select_for_update().filter(pk=offer.order_id).first()
        if not order:
            raise ApiError("Order not found.", code="not_found", http_status=404)

        post_commit_error = None
        result_order = None

        if offer.status != Offer.Status.PENDING:
            post_commit_error = ApiError(
                f"Offer is no longer pending (status: {offer.status}).",
                code="offer_not_pending",
                http_status=409,
                details={"offer_status": offer.status},
            )
        elif offer.expires_at <= now:
            # Late accept: commit the expiry and requeue dispatch for the next rider.
            offer.status = Offer.Status.EXPIRED
            offer.responded_at = now
            offer.save(update_fields=["status", "responded_at"])
            if order.status == Order.Status.READY and order.rider_id is None:
                enqueue_dispatch(order.id)
            post_commit_error = ApiError(
                "Offer has expired. The order was offered to the next rider.",
                code="offer_expired",
                http_status=409,
                details={"expired_at": offer.expires_at.isoformat()},
            )
        elif (
            order.status != Order.Status.READY
            or order.rider_id is not None
            or order.payment_status != Order.PaymentStatus.PAID
            or order.status == Order.Status.CANCELLED
        ):
            offer.status = Offer.Status.SUPERSEDED
            offer.responded_at = now
            offer.save(update_fields=["status", "responded_at"])
            post_commit_error = ApiError(
                "Order is no longer available for assignment.",
                code="order_unavailable",
                http_status=409,
                details={"order_status": order.status},
            )
        elif not rider_is_online(rider, now):
            offer.status = Offer.Status.EXPIRED
            offer.responded_at = now
            offer.save(update_fields=["status", "responded_at"])
            if order.status == Order.Status.READY and order.rider_id is None:
                enqueue_dispatch(order.id)
            post_commit_error = ApiError(
                "Rider is offline. Send a location ping before accepting.",
                code="rider_offline",
                http_status=409,
            )
        else:
            active_count = Order.objects.filter(
                rider_id=rider.id,
                status__in=[Order.Status.READY, Order.Status.PICKED_UP],
            ).count()
            if active_count >= rider.capacity:
                offer.status = Offer.Status.SUPERSEDED
                offer.responded_at = now
                offer.save(update_fields=["status", "responded_at"])
                enqueue_dispatch(order.id)
                post_commit_error = ApiError(
                    "Rider is at capacity and cannot take another order.",
                    code="rider_capacity_full",
                    http_status=409,
                    details={"capacity": rider.capacity, "active_orders": active_count},
                )
            else:
                offer.status = Offer.Status.ACCEPTED
                offer.responded_at = now
                offer.save(update_fields=["status", "responded_at"])
                order.rider = rider
                order.assigned_at = now
                order.save(update_fields=["rider", "assigned_at"])
                result_order = Order.objects.select_related("restaurant", "customer", "rider").get(pk=order.id)

    if post_commit_error:
        raise post_commit_error
    offer = Offer.objects.select_related("order", "rider").get(pk=offer.pk)
    return offer, result_order


def process_payment_event(event_id, event_type, data, payload):
    """Idempotently process a verified provider event keyed by the provider event id."""
    if not event_id or not isinstance(event_id, str):
        raise ApiError("Event id is required.", code="validation_error", http_status=400)
    order_id = (data or {}).get("order_id") if isinstance(data, dict) else None
    try:
        with transaction.atomic():
            existing = PaymentEvent.objects.select_for_update().filter(pk=event_id).first()
            if existing:
                order = Order.objects.filter(pk=existing.order_id).first() if existing.order_id else None
                return {"duplicate": True, "event_id": event_id, "order": order}
            order = None
            if order_id:
                order = Order.objects.select_for_update().filter(pk=order_id).first()
            event = PaymentEvent.objects.create(
                id=event_id,
                type=str(event_type or ""),
                order=order,
                payload=payload if isinstance(payload, dict) else {"raw": payload},
                status="processed",
            )
            if order is not None and event_type == "payment.succeeded":
                if order.status == Order.Status.CANCELLED:
                    event.status = "ignored_order_cancelled"
                elif order.payment_status == Order.PaymentStatus.PAID:
                    event.status = "already_paid"
                else:
                    amount = (data or {}).get("amount")
                    order.payment_status = Order.PaymentStatus.PAID
                    order.payment_amount = _to_money(amount, str(order.total)) if amount is not None else order.total
                    order.payment_id = str(event_id)
                    order.save(update_fields=["payment_status", "payment_amount", "payment_id"])
            event.save(update_fields=["status"])
    except IntegrityError:
        existing = PaymentEvent.objects.filter(pk=event_id).first()
        order = Order.objects.filter(pk=existing.order_id).first() if existing and existing.order_id else None
        return {"duplicate": True, "event_id": event_id, "order": order}
    order = Order.objects.select_related("restaurant", "customer", "rider").filter(pk=order_id).first() if order_id else None
    return {"duplicate": False, "event_id": event_id, "order": order}
