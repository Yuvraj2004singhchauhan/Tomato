import logging
import math
from datetime import timedelta

from django.conf import settings
from django.db import connection, transaction
from django.db.models import Count, F, Q
from django.db.models.functions import Now
from django.utils import timezone

from .geo import bounding_box, haversine_m
from .models import DispatchJob, Offer, Order, Rider

logger = logging.getLogger("tomato.dispatch")


def enqueue_dispatch(order_id, delay_seconds=0.0):
    """Add a dispatch job to the durable queue. Never called inside an HTTP request directly
    except to enqueue work for the background worker."""
    run_after = timezone.now() + timedelta(seconds=delay_seconds)
    existing = (
        DispatchJob.objects.filter(kind=DispatchJob.Kind.DISPATCH_ORDER, order_id=order_id, status=DispatchJob.Status.QUEUED)
        .order_by("run_after")
        .first()
    )
    if existing:
        if run_after < existing.run_after:
            DispatchJob.objects.filter(pk=existing.pk).update(run_after=run_after, updated_at=timezone.now())
            existing.run_after = run_after
        return existing
    return DispatchJob.objects.create(
        kind=DispatchJob.Kind.DISPATCH_ORDER,
        order_id=order_id,
        run_after=run_after,
        status=DispatchJob.Status.QUEUED,
    )


def _surge_multiplier(order):
    """Simple demand/supply signal recorded on the order and used by the UI/driver app."""
    try:
        ready_unassigned = Order.objects.filter(
            restaurant_id=order.restaurant_id, status=Order.Status.READY, rider__isnull=True
        ).count()
        cutoff = timezone.now() - timedelta(seconds=settings.RIDER_OFFLINE_SECONDS)
        available = Rider.objects.filter(
            is_online=True, last_seen__gte=cutoff, lat__isnull=False, lng__isnull=False
        ).count()
        ratio = ready_unassigned / max(1, available)
        return round(min(2.5, max(1.0, 1.0 + 0.25 * max(0, ratio - 1))), 2)
    except Exception:
        return 1.0


def dispatch_order(order_id):
    """Try to create one offer for a READY order.

    Runs in a single transaction with row locks on the order. Returns
    'offered', 'skip' or 'retry'.
    """
    now = timezone.now()
    cutoff = now - timedelta(seconds=settings.RIDER_OFFLINE_SECONDS)
    with transaction.atomic():
        order = Order.objects.select_for_update().filter(pk=order_id).first()
        if not order:
            return "skip"
        if order.status != Order.Status.READY or order.rider_id is not None:
            return "skip"
        if order.payment_status != Order.PaymentStatus.PAID:
            return "skip"

        pending = Offer.objects.select_for_update().filter(order_id=order.id, status=Offer.Status.PENDING).first()
        if pending:
            if pending.expires_at > now:
                return "skip"
            pending.status = Offer.Status.EXPIRED
            pending.responded_at = now
            pending.save(update_fields=["status", "responded_at"])

        # Skip riders with a pending offer or one that just expired/failed, but
        # let the order cycle back to them after a cooldown. Without the
        # cooldown, an order with more riders than available offers would be
        # stuck forever once every rider let one offer expire.
        cooldown_cutoff = now - timedelta(seconds=settings.OFFER_RETRY_COOLDOWN_SECONDS)
        offered_rider_ids = set(
            Offer.objects.filter(order_id=order.id)
            .filter(
                Q(status=Offer.Status.PENDING)
                | Q(
                    status__in=[Offer.Status.EXPIRED, Offer.Status.SUPERSEDED],
                    responded_at__gte=cooldown_cutoff,
                )
            )
            .values_list("rider_id", flat=True)
        )

        rest_lat, rest_lng = order.restaurant.lat, order.restaurant.lng
        radius = settings.DISPATCH_RADIUS_METERS
        min_lat, max_lat, min_lng, max_lng = bounding_box(rest_lat, rest_lng, radius)

        active_filter = Q(
            orders__status__in=[Order.Status.READY, Order.Status.PICKED_UP],
            orders__rider__isnull=False,
        )
        candidates = (
            Rider.objects.filter(
                is_online=True,
                last_seen__gte=cutoff,
                lat__isnull=False,
                lng__isnull=False,
                lat__gte=min_lat,
                lat__lte=max_lat,
                lng__gte=min_lng,
                lng__lte=max_lng,
            )
            .exclude(id__in=offered_rider_ids)
            .annotate(active_count=Count("orders", filter=active_filter, distinct=True))
            .filter(active_count__lt=F("capacity"))
        )

        scored = []
        for rider in candidates:
            dist = haversine_m(rider.lat, rider.lng, rest_lat, rest_lng)
            if dist is None or dist > radius:
                continue
            # Rooms for more than one order are preferred slightly when demand is high.
            free_slots = max(1, rider.capacity - rider.active_count)
            score = dist / (1.0 + 0.05 * (free_slots - 1))
            scored.append((score, dist, rider))
        scored.sort(key=lambda item: (item[0], item[1]))

        if not scored:
            # Make sure a retry job exists even if this was called from a stale path.
            return "retry"

        _, dist, rider = scored[0]
        surge = _surge_multiplier(order)
        expires_at = now + timedelta(seconds=settings.OFFER_TIMEOUT_SECONDS)
        Offer.objects.create(
            order=order,
            rider=rider,
            status=Offer.Status.PENDING,
            expires_at=expires_at,
        )
        if abs((order.surge_multiplier or 1.0) - surge) > 0.001:
            order.surge_multiplier = surge
            order.save(update_fields=["surge_multiplier"])
        logger.info(
            "offer_created order=%s rider=%s distance_m=%.1f expires_at=%s",
            order.id,
            rider.id,
            dist,
            expires_at.isoformat(),
        )
        return "offered"


def expire_overdue_offers(limit=100):
    now = timezone.now()
    offer_ids = list(
        Offer.objects.filter(status=Offer.Status.PENDING, expires_at__lte=now).values_list("id", flat=True)[:limit]
    )
    expired = 0
    for offer_id in offer_ids:
        with transaction.atomic():
            offer = Offer.objects.select_for_update().select_related("order").filter(pk=offer_id).first()
            if not offer or offer.status != Offer.Status.PENDING or offer.expires_at > now:
                continue
            offer.status = Offer.Status.EXPIRED
            offer.responded_at = now
            offer.save(update_fields=["status", "responded_at"])
            expired += 1
            order = offer.order
            if order.status == Order.Status.READY and order.rider_id is None:
                enqueue_dispatch(order.id)
    return expired


def mark_offline_riders():
    now = timezone.now()
    cutoff = now - timedelta(seconds=settings.RIDER_OFFLINE_SECONDS)
    return Rider.objects.filter(is_online=True).filter(Q(last_seen__lt=cutoff) | Q(last_seen__isnull=True)).update(
        is_online=False
    )


def reset_stale_jobs():
    now = timezone.now()
    stale = now - timedelta(minutes=3)
    return DispatchJob.objects.filter(status=DispatchJob.Status.PROCESSING, updated_at__lt=stale).update(
        status=DispatchJob.Status.QUEUED, run_after=now, updated_at=now
    )


def claim_and_process_jobs(limit=25):
    now = timezone.now()
    with transaction.atomic():
        qs = DispatchJob.objects.filter(status=DispatchJob.Status.QUEUED, run_after__lte=now).order_by("run_after")
        if connection.features.has_select_for_update_skip_locked:
            qs = qs.select_for_update(skip_locked=True)
        jobs = list(qs[:limit])
        if jobs:
            DispatchJob.objects.filter(
                id__in=[j.id for j in jobs], status=DispatchJob.Status.QUEUED
            ).update(status=DispatchJob.Status.PROCESSING, updated_at=now)
    for job in jobs:
        process_job(job.id)
    return len(jobs)


def process_job(job_id):
    job = DispatchJob.objects.filter(pk=job_id).first()
    if not job:
        return
    now = timezone.now()
    try:
        action = dispatch_order(job.order_id)
    except Exception:
        logger.exception("dispatch_job_failed job=%s order=%s", job.id, job.order_id)
        action = "retry"
    if action == "retry":
        DispatchJob.objects.filter(pk=job.id).update(
            status=DispatchJob.Status.QUEUED,
            run_after=now + timedelta(seconds=settings.DISPATCH_RETRY_SECONDS),
            attempts=F("attempts") + 1,
            updated_at=now,
        )
    else:
        DispatchJob.objects.filter(pk=job.id).update(status=DispatchJob.Status.DONE, updated_at=now)


def run_once():
    expired = expire_overdue_offers()
    offline = mark_offline_riders()
    jobs = claim_and_process_jobs()
    # Small cleanup so the jobs table stays bounded.
    if jobs:
        DispatchJob.objects.filter(status=DispatchJob.Status.DONE, updated_at__lt=timezone.now() - timedelta(minutes=10)).delete()
    return {"expired_offers": expired, "offline_riders": offline, "jobs": jobs}
