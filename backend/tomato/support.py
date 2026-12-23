import re
from datetime import timedelta

from django.conf import settings
from django.utils import timezone

from .geo import estimate_eta
from .models import DelayClassification, Order, Rider, SupportLog
from .serializers import iso, offer_to_dict

REASON_LABELS = {
    "AWAITING_PAYMENT": "Payment has not succeeded yet",
    "RESTAURANT_NOT_ACCEPTED": "The restaurant has not accepted the order",
    "KITCHEN_PREP_DELAY": "The restaurant is taking longer than expected to prepare the order",
    "AWAITING_RIDER": "No rider has accepted the order yet",
    "RIDER_PICKUP_DELAY": "The assigned rider is taking longer than expected to reach the restaurant",
    "RIDER_TRANSIT_DELAY": "The rider is on the way and is behind the expected delivery time",
    "LATE_DELIVERY": "The order was delivered after the delivery SLA",
    "ON_TIME": "The order is on time",
    "IN_PREPARATION": "The restaurant is preparing the order",
    "AWAITING_PICKUP": "The rider has accepted and is heading to the restaurant",
    "IN_TRANSIT": "The rider has picked up the order and is on the way",
    "CANCELLED": "The order was cancelled",
}


def classify_delay(order, now=None, persist=True):
    """Deterministic, explainable delay classification based on real order timestamps."""
    now = now or timezone.now()
    elapsed = max(0.0, (now - order.created_at).total_seconds())
    pickup_sla = settings.SLA_PICKUP_SECONDS
    delivery_sla = settings.SLA_DELIVERY_SECONDS
    reasons = []
    primary = "ON_TIME"
    is_late = False
    explanation = ""

    def add(code, detail):
        reasons.append({"code": code, "label": REASON_LABELS.get(code, code), "detail": detail})

    if order.status == Order.Status.CANCELLED:
        primary = "CANCELLED"
        add("CANCELLED", "The order was cancelled and will not be delivered.")
    elif order.status == Order.Status.DELIVERED:
        delivered_after = (order.delivered_at - order.created_at).total_seconds() if order.delivered_at else elapsed
        if delivered_after > delivery_sla:
            primary = "LATE_DELIVERY"
            is_late = True
            add(
                "LATE_DELIVERY",
                f"Delivered in {delivered_after / 60:.1f} minutes against a {delivery_sla / 60:.0f} minute SLA.",
            )
        else:
            add("ON_TIME", f"Delivered on time in {delivered_after / 60:.1f} minutes.")
    elif order.payment_status != Order.PaymentStatus.PAID:
        primary = "AWAITING_PAYMENT"
        is_late = elapsed > pickup_sla
        add("AWAITING_PAYMENT", "Payment is still pending, so the restaurant cannot accept the order.")
    elif order.status == Order.Status.PLACED:
        if elapsed > 120:
            primary = "RESTAURANT_NOT_ACCEPTED"
            is_late = elapsed > pickup_sla
            add(
                "RESTAURANT_NOT_ACCEPTED",
                f"Paid {elapsed / 60:.1f} minutes ago, but the restaurant has not accepted it yet.",
            )
        else:
            add("IN_PREPARATION", "The order is newly placed and is waiting for the restaurant to accept.")
    elif order.status == Order.Status.ACCEPTED:
        since_accept = (now - order.accepted_at).total_seconds() if order.accepted_at else elapsed
        if since_accept > pickup_sla * 0.6:
            primary = "KITCHEN_PREP_DELAY"
            is_late = elapsed > pickup_sla
            add(
                "KITCHEN_PREP_DELAY",
                f"Accepted {since_accept / 60:.1f} minutes ago and not marked READY yet.",
            )
        else:
            add("IN_PREPARATION", f"Accepted {since_accept / 60:.1f} minutes ago; the kitchen is preparing it.")
    elif order.status == Order.Status.READY:
        if order.rider_id is None:
            since_ready = (now - order.ready_at).total_seconds() if order.ready_at else 0
            primary = "AWAITING_RIDER"
            is_late = since_ready > 180 or elapsed > pickup_sla
            add(
                "AWAITING_RIDER",
                f"Ready for {since_ready / 60:.1f} minutes but no rider has accepted the offer yet.",
            )
        else:
            since_assigned = (now - order.assigned_at).total_seconds() if order.assigned_at else 0
            if since_assigned > 300:
                primary = "RIDER_PICKUP_DELAY"
                is_late = elapsed > pickup_sla
                add(
                    "RIDER_PICKUP_DELAY",
                    f"Rider accepted {since_assigned / 60:.1f} minutes ago and has not picked up yet.",
                )
            else:
                add("AWAITING_PICKUP", f"Rider accepted {since_assigned / 60:.1f} minutes ago and is heading to the restaurant.")
    elif order.status == Order.Status.PICKED_UP:
        eta = estimate_eta(order, order.rider, now)
        since_pickup = (now - order.picked_up_at).total_seconds() if order.picked_up_at else 0
        projected_total = elapsed + eta["eta_seconds"]
        if projected_total > delivery_sla + 300:
            primary = "RIDER_TRANSIT_DELAY"
            is_late = True
            add(
                "RIDER_TRANSIT_DELAY",
                f"Rider has been on the way for {since_pickup / 60:.1f} minutes with about "
                f"{eta['eta_minutes']:.0f} minutes remaining.",
            )
        else:
            is_late = elapsed > delivery_sla
            add("IN_TRANSIT", f"Rider is on the way; ETA about {eta['eta_minutes']:.0f} minutes.")
        if elapsed > delivery_sla:
            is_late = True

    if is_late and primary in ("ON_TIME", "IN_TRANSIT", "AWAITING_PICKUP", "IN_PREPARATION"):
        if not reasons:
            add(primary, "Order is past the expected time.")
        is_late = True

    if is_late:
        delay_seconds = max(0.0, elapsed - delivery_sla)
        if order.status == Order.Status.DELIVERED and order.delivered_at:
            delay_seconds = max(0.0, (order.delivered_at - order.created_at).total_seconds() - delivery_sla)
        delay_minutes = round(delay_seconds / 60.0, 1)
    else:
        delay_minutes = 0.0

    main = reasons[0] if reasons else {"code": primary, "label": REASON_LABELS.get(primary, primary), "detail": ""}
    explanation = main["detail"] or main["label"]
    result = {
        "order_id": str(order.id),
        "order_status": order.status,
        "primary_reason": primary,
        "primary_reason_label": REASON_LABELS.get(primary, primary),
        "reasons": reasons,
        "is_late": bool(is_late),
        "delay_minutes": delay_minutes,
        "elapsed_minutes": round(elapsed / 60.0, 1),
        "sla_pickup_minutes": round(pickup_sla / 60.0, 1),
        "sla_delivery_minutes": round(delivery_sla / 60.0, 1),
        "explanation": explanation,
        "computed_at": iso(now),
    }
    if persist:
        try:
            DelayClassification.objects.update_or_create(
                order=order,
                defaults={
                    "primary_reason": primary,
                    "reasons": reasons,
                    "is_late": bool(is_late),
                    "delay_minutes": delay_minutes,
                },
            )
        except Exception:
            pass
    return result


def _tool_order(order):
    return {
        "order_id": str(order.id),
        "status": order.status,
        "payment_status": order.payment_status,
        "total": float(order.total or 0),
        "created_at": iso(order.created_at),
        "accepted_at": iso(order.accepted_at),
        "ready_at": iso(order.ready_at),
        "assigned_at": iso(order.assigned_at),
        "picked_up_at": iso(order.picked_up_at),
        "delivered_at": iso(order.delivered_at),
        "cancelled_at": iso(order.cancelled_at),
        "rider_id": str(order.rider_id) if order.rider_id else None,
        "restaurant": {"id": str(order.restaurant_id), "name": order.restaurant.name},
    }


def _tool_rider_location(order, now):
    rider = order.rider
    if not rider:
        return {"assigned": False}
    age = (now - rider.last_seen).total_seconds() if rider.last_seen else None
    return {
        "assigned": True,
        "rider_id": str(rider.id),
        "lat": rider.lat,
        "lng": rider.lng,
        "last_seen": iso(rider.last_seen),
        "seconds_since_last_ping": round(age, 1) if age is not None else None,
        "online": age is not None and age <= settings.RIDER_OFFLINE_SECONDS,
    }


def _resolve_order(user, order_id):
    qs = Order.objects.select_related("restaurant", "customer", "rider").all()
    if user.role == "customer":
        qs = qs.filter(customer__user=user)
    elif user.role == "restaurant":
        qs = qs.filter(restaurant__owner=user)
    elif user.role == "rider":
        rider = getattr(user, "rider", None)
        qs = qs.filter(rider=rider) if rider else qs.none()
    elif user.role != "admin" and not user.is_superuser:
        qs = qs.none()
    if order_id:
        order = qs.filter(pk=order_id).first()
        if order:
            return order, "found_by_id"
        # Also accept short id prefix (first 8 chars) for human questions.
        if isinstance(order_id, str) and len(order_id) >= 6:
            matches = list(qs.filter(id__startswith=order_id.lower())[:2])
            if len(matches) == 1:
                return matches[0], "found_by_short_id"
        return None, "not_found"
    order = (
        qs.exclude(status__in=[Order.Status.DELIVERED, Order.Status.CANCELLED])
        .order_by("-created_at")
        .first()
        or qs.order_by("-created_at").first()
    )
    return order, "found_latest" if order else "no_orders"


def _detect_intent(question):
    q = (question or "").lower()
    if re.search(r"\b(why|late|delay|delayed|late\s+reason|classify)\b", q):
        return "why_late"
    if re.search(r"\b(where|track|location|rider|status|eta|arrive|arriving)\b", q):
        return "where_is_order"
    return "general_status"


def ask_support(user, question, order_id=None):
    now = timezone.now()
    intent = _detect_intent(question)
    tool_calls = []
    order, resolve_mode = _resolve_order(user, order_id)
    tool_calls.append(
        {
            "tool": "resolve_order",
            "arguments": {"order_id": str(order_id) if order_id else None},
            "result": {"mode": resolve_mode, "order_id": str(order.id) if order else None},
        }
    )
    if order is None:
        answer = (
            "I could not find an order for your account, so I cannot give a status. "
            "Please provide a valid order ID that belongs to you."
        )
        log = SupportLog.objects.create(
            user=user, order=None, question=question, answer=answer, intent=intent, tool_calls=tool_calls
        )
        return {
            "answer": answer,
            "intent": intent,
            "grounded": True,
            "order_id": None,
            "order_status": None,
            "tools_used": ["resolve_order"],
            "tool_calls": tool_calls,
            "support_log_id": str(log.id),
        }

    short_id = str(order.id)[:8]
    id_call = {"tool": "get_order", "arguments": {"order_id": str(order.id)}, "result": _tool_order(order)}
    tool_calls.append(id_call)
    rider_call = {
        "tool": "get_rider_location",
        "arguments": {"order_id": str(order.id)},
        "result": _tool_rider_location(order, now),
    }
    tool_calls.append(rider_call)
    eta = estimate_eta(order, order.rider, now)
    eta_call = {
        "tool": "estimate_eta",
        "arguments": {"order_id": str(order.id)},
        "result": eta,
    }
    tool_calls.append(eta_call)
    classification = None
    if intent == "why_late":
        classification = classify_delay(order, now)
        tool_calls.append(
            {"tool": "classify_delay", "arguments": {"order_id": str(order.id)}, "result": classification}
        )

    status = order.status
    if intent == "why_late" and classification is not None:
        if status == Order.Status.CANCELLED:
            answer = f"Order {short_id} is CANCELLED. {classification['explanation']}"
        elif classification["is_late"]:
            answer = (
                f"Order {short_id} is {status} and is late by about {classification['delay_minutes']:.0f} minutes. "
                f"Main delay reason: {classification['primary_reason_label']}. {classification['explanation']}"
            )
        else:
            answer = (
                f"Order {short_id} is {status} and is not late yet "
                f"({classification['elapsed_minutes']:.0f} minutes since it was placed, "
                f"SLA {classification['sla_delivery_minutes']:.0f} minutes). "
                f"Current reason code: {classification['primary_reason']} - {classification['explanation']}"
            )
    elif status == Order.Status.PLACED:
        if order.payment_status != Order.PaymentStatus.PAID:
            answer = (
                f"Order {short_id} is PLACED and waiting for payment. "
                "The restaurant cannot accept it until the payment webhook confirms payment."
            )
        else:
            answer = (
                f"Order {short_id} is PLACED. Payment succeeded, and the restaurant has not accepted it yet. "
                f"Estimated delivery in about {eta['eta_minutes']:.0f} minutes."
            )
    elif status == Order.Status.ACCEPTED:
        answer = (
            f"Order {short_id} is ACCEPTED. The restaurant is preparing it. "
            f"Estimated delivery in about {eta['eta_minutes']:.0f} minutes."
        )
    elif status == Order.Status.READY and order.rider_id is None:
        answer = (
            f"Order {short_id} is READY, and dispatch is still looking for a nearby rider. "
            "No rider has accepted the offer yet."
        )
    elif status == Order.Status.READY and order.rider_id is not None:
        rl = _tool_rider_location(order, now)
        loc = (
            f"Rider {str(order.rider_id)[:8]} was last seen at {rl['lat']:.5f}, {rl['lng']:.5f} "
            f"{rl['seconds_since_last_ping']:.0f} seconds ago and is heading to the restaurant."
            if rl.get("lat") is not None
            else f"Rider {str(order.rider_id)[:8]} is assigned and heading to the restaurant."
        )
        answer = f"Order {short_id} is READY. {loc} Estimated delivery in about {eta['eta_minutes']:.0f} minutes."
    elif status == Order.Status.PICKED_UP:
        rl = _tool_rider_location(order, now)
        loc = (
            f"The rider was last seen at {rl['lat']:.5f}, {rl['lng']:.5f} "
            f"{rl['seconds_since_last_ping']:.0f} seconds ago."
            if rl.get("lat") is not None
            else "Rider location is not available."
        )
        answer = (
            f"Order {short_id} is PICKED_UP and on the way. {loc} "
            f"Estimated delivery in about {eta['eta_minutes']:.0f} minutes."
        )
    elif status == Order.Status.DELIVERED:
        answer = f"Order {short_id} is DELIVERED. It was delivered at {iso(order.delivered_at)}."
    elif status == Order.Status.CANCELLED:
        answer = f"Order {short_id} is CANCELLED. It was cancelled at {iso(order.cancelled_at)}."
    else:
        answer = f"Order {short_id} is {status}."

    log = SupportLog.objects.create(
        user=user, order=order, question=question, answer=answer, intent=intent, tool_calls=tool_calls
    )
    response = {
        "answer": answer,
        "intent": intent,
        "grounded": True,
        "order_id": str(order.id),
        "order_status": status,
        "payment_status": order.payment_status,
        "eta_seconds": eta["eta_seconds"],
        "eta_minutes": eta["eta_minutes"],
        "tools_used": [c["tool"] for c in tool_calls],
        "tool_calls": tool_calls,
        "support_log_id": str(log.id),
    }
    if classification is not None:
        response["classification"] = classification
        response["delay_reason"] = classification["primary_reason"]
        response["is_late"] = classification["is_late"]
    return response
