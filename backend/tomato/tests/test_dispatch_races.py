from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

from django.db import close_old_connections, connections
from django.test import TransactionTestCase, override_settings
from django.utils import timezone

from tomato import dispatch
from tomato.errors import ApiError
from tomato.models import DispatchJob, Offer, Order
from tomato.services import accept_offer

from .helpers import make_customer, make_ready_order, make_restaurant, make_rider


class DispatchRaceTests(TransactionTestCase):
    def setUp(self):
        self.cust_user, self.customer = make_customer()
        self.rest_user, self.restaurant = make_restaurant()

    def test_parallel_accept_same_offer_only_one_wins(self):
        _, rider = make_rider()
        order = make_ready_order(self.customer, self.restaurant)
        offer = Offer.objects.create(
            order=order, rider=rider, expires_at=timezone.now() + timedelta(seconds=30)
        )

        def attempt():
            close_old_connections()
            try:
                accept_offer(rider.id, offer.id)
                return "ok"
            except ApiError as exc:
                return exc.code
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _: attempt(), range(2)))
        self.assertEqual(sorted(results), sorted(["ok", "offer_not_pending"]))
        offer.refresh_from_db()
        order.refresh_from_db()
        self.assertEqual(offer.status, Offer.Status.ACCEPTED)
        self.assertEqual(order.rider_id, rider.id)
        self.assertEqual(Order.objects.filter(rider=rider).count(), 1)

    def test_capacity_race_between_two_orders_for_one_rider(self):
        _, rider = make_rider(capacity=1)
        order1 = make_ready_order(self.customer, self.restaurant)
        order2 = make_ready_order(self.customer, self.restaurant)
        offer1 = Offer.objects.create(order=order1, rider=rider, expires_at=timezone.now() + timedelta(seconds=30))
        offer2 = Offer.objects.create(order=order2, rider=rider, expires_at=timezone.now() + timedelta(seconds=30))

        def attempt(offer_id):
            close_old_connections()
            try:
                accept_offer(rider.id, offer_id)
                return "ok"
            except ApiError as exc:
                return exc.code
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(attempt, [offer1.id, offer2.id]))
        self.assertEqual(sorted(results), sorted(["ok", "rider_capacity_full"]))
        self.assertEqual(Order.objects.filter(rider=rider).count(), 1)
        # Capacity of one is never exceeded.
        self.assertEqual(
            Order.objects.filter(rider=rider, status__in=[Order.Status.READY, Order.Status.PICKED_UP]).count(), 1
        )

    def test_accept_after_timeout_is_rejected_and_requeues(self):
        _, rider = make_rider()
        order = make_ready_order(self.customer, self.restaurant)
        offer = Offer.objects.create(
            order=order, rider=rider, expires_at=timezone.now() - timedelta(seconds=1)
        )
        with self.assertRaises(ApiError) as ctx:
            accept_offer(rider.id, offer.id)
        self.assertEqual(ctx.exception.code, "offer_expired")
        offer.refresh_from_db()
        order.refresh_from_db()
        self.assertEqual(offer.status, Offer.Status.EXPIRED)
        self.assertIsNone(order.rider_id)
        self.assertTrue(DispatchJob.objects.filter(order=order, status=DispatchJob.Status.QUEUED).exists())

    def test_parallel_dispatch_jobs_create_one_pending_offer(self):
        _, rider = make_rider()
        order = make_ready_order(self.customer, self.restaurant)
        for _ in range(5):
            dispatch.enqueue_dispatch(order.id)

        def run(_):
            close_old_connections()
            try:
                return dispatch.dispatch_order(order.id)
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(run, range(4)))
        self.assertEqual(Offer.objects.filter(order=order, status=Offer.Status.PENDING).count(), 1)
        self.assertEqual(Offer.objects.filter(order=order).count(), 1)

    @override_settings(OFFER_TIMEOUT_SECONDS=1)
    def test_expired_offer_moves_to_next_rider(self):
        _, rider1 = make_rider(lat=12.97, lng=77.59)
        _, rider2 = make_rider(lat=12.98, lng=77.60)
        order = make_ready_order(self.customer, self.restaurant)
        first = Offer.objects.create(
            order=order, rider=rider1, expires_at=timezone.now() - timedelta(seconds=1)
        )
        dispatch.expire_overdue_offers()
        first.refresh_from_db()
        self.assertEqual(first.status, Offer.Status.EXPIRED)
        # Dispatch should now offer to rider2, since rider1 already had an offer.
        action = dispatch.dispatch_order(order.id)
        self.assertEqual(action, "offered")
        offers = Offer.objects.filter(order=order, status=Offer.Status.PENDING)
        self.assertEqual(offers.count(), 1)
        self.assertEqual(offers.first().rider_id, rider2.id)

    @override_settings(RIDER_OFFLINE_SECONDS=60)
    def test_silent_rider_goes_offline_and_gets_no_offer(self):
        old = timezone.now() - timedelta(seconds=61)
        _, rider = make_rider(online=True, last_seen=old)
        order = make_ready_order(self.customer, self.restaurant)
        changed = dispatch.mark_offline_riders()
        self.assertGreaterEqual(changed, 1)
        rider.refresh_from_db()
        self.assertFalse(rider.is_online)
        action = dispatch.dispatch_order(order.id)
        self.assertEqual(action, "retry")
        self.assertEqual(Offer.objects.filter(order=order).count(), 0)

    def test_rider_capacity_two_allows_two_then_blocks_third(self):
        _, rider = make_rider(capacity=2)
        orders = [make_ready_order(self.customer, self.restaurant) for _ in range(3)]
        accepted = 0
        for order in orders:
            offer = Offer.objects.create(
                order=order, rider=rider, expires_at=timezone.now() + timedelta(seconds=30)
            )
            try:
                accept_offer(rider.id, offer.id)
                accepted += 1
            except ApiError as exc:
                self.assertEqual(exc.code, "rider_capacity_full")
        self.assertEqual(accepted, 2)
        self.assertEqual(Order.objects.filter(rider=rider).count(), 2)
