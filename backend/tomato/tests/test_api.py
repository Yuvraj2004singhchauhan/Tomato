import hashlib
import hmac
import json
import time
import uuid

from django.conf import settings
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from tomato import dispatch
from tomato.auth import create_token
from tomato.models import DispatchJob, Offer, Order

from .helpers import make_customer, make_ready_order, make_restaurant, make_rider


def auth(token):
    return {"HTTP_AUTHORIZATION": f"Bearer {token}"}


class ApiTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.cust_user, self.customer = make_customer()
        self.rest_user, self.restaurant = make_restaurant()
        self.rider_user, self.rider = make_rider()
        self.cust_token = create_token(self.cust_user, actor_id=self.customer.id)
        self.rest_token = create_token(self.rest_user, actor_id=self.restaurant.id)
        self.rider_token = create_token(self.rider_user, actor_id=self.rider.id)
        self.admin = self.cust_user.__class__.objects.create(
            username="admin@test.local", email="admin@test.local", role="admin", is_superuser=True
        )
        self.admin_token = create_token(self.admin)

    def post(self, path, body=None, token=None, **extra):
        headers = auth(token) if token else {}
        headers.update(extra)
        return self.client.post(path, data=json.dumps(body or {}), content_type="application/json", **headers)

    def get(self, path, token=None):
        headers = auth(token) if token else {}
        return self.client.get(path, **headers)

    def _order(self, key=None):
        key = key or str(uuid.uuid4())
        resp = self.post(
            "/api/orders",
            {"restaurant_id": str(self.restaurant.id), "total": 25, "items": [{"name": "Pizza", "price": 25}]},
            self.cust_token,
            HTTP_IDEMPOTENCY_KEY=key,
        )
        self.assertEqual(resp.status_code, 201, resp.data)
        return resp.json()

    def _webhook(self, event_id, order_id, amount=25, ts=None, secret=None, signature=None):
        payload = {"id": event_id, "type": "payment.succeeded", "data": {"order_id": order_id, "amount": amount}}
        raw = json.dumps(payload, separators=(",", ":")).encode()
        ts = str(int(time.time()) if ts is None else ts)
        secret = secret or settings.PAYMENT_WEBHOOK_SECRET
        sig = signature or hmac.new(secret.encode(), f"{ts}.".encode() + raw, hashlib.sha256).hexdigest()
        return self.client.post(
            "/api/payments/webhook",
            data=raw,
            content_type="application/json",
            HTTP_X_SIGNATURE=f"t={ts},v1={sig}",
        )

    def test_order_idempotency_same_key_returns_same_order(self):
        key = "same-key"
        first = self._order(key)
        second = self.post(
            "/api/orders", {"restaurant_id": str(self.restaurant.id), "total": 25}, self.cust_token,
            HTTP_IDEMPOTENCY_KEY=key,
        )
        self.assertEqual(second.status_code, 409)  # different body => conflict
        same = self.post(
            "/api/orders",
            {"restaurant_id": str(self.restaurant.id), "total": 25, "items": [{"name": "Pizza", "price": 25}]},
            self.cust_token,
            HTTP_IDEMPOTENCY_KEY=key,
        )
        self.assertEqual(same.status_code, 200)
        self.assertEqual(same.json()["id"], first["id"])
        self.assertEqual(Order.objects.count(), 1)

    def test_missing_idempotency_key_is_validation_error(self):
        resp = self.post("/api/orders", {"restaurant_id": str(self.restaurant.id), "total": 10}, self.cust_token)
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.json()["error"]["code"], "idempotency_key_required")

    def test_payment_gate_and_state_machine(self):
        order = self._order()
        resp = self.post(f"/api/orders/{order['id']}/status", {"status": "ACCEPTED"}, self.rest_token)
        self.assertEqual(resp.status_code, 409)
        self.assertEqual(resp.json()["error"]["code"], "payment_required")

        forged = self._webhook("evt-forged-" + uuid.uuid4().hex, order["id"], secret="bad")
        self.assertEqual(forged.status_code, 401)
        stale_ts = int(time.time()) - 99999
        stale = self._webhook("evt-stale-" + uuid.uuid4().hex, order["id"], ts=stale_ts)
        self.assertEqual(stale.status_code, 401)

        event_id = "evt-" + uuid.uuid4().hex
        ok = self._webhook(event_id, order["id"])
        self.assertEqual(ok.status_code, 200)
        self.assertEqual(ok.json()["payment_status"], "paid")
        replay = self._webhook(event_id, order["id"])
        self.assertEqual(replay.status_code, 200)
        self.assertTrue(replay.json()["duplicate"])

        # Illegal jump PLACED -> READY.
        jump = self.post(f"/api/orders/{order['id']}/status", {"status": "READY"}, self.rest_token)
        self.assertEqual(jump.status_code, 409)
        self.assertEqual(jump.json()["error"]["code"], "illegal_transition")

        accepted = self.post(f"/api/orders/{order['id']}/status", {"status": "ACCEPTED"}, self.rest_token)
        self.assertEqual(accepted.status_code, 200)
        with self.captureOnCommitCallbacks(execute=True):
            ready = self.post(f"/api/orders/{order['id']}/status", {"status": "READY"}, self.rest_token)
        self.assertEqual(ready.status_code, 200)
        # The HTTP request only enqueued a job; dispatch runs in the worker, never in the request.
        self.assertTrue(DispatchJob.objects.filter(order_id=order["id"], status=DispatchJob.Status.QUEUED).exists())
        dispatch.dispatch_order(order["id"])
        self.assertTrue(Offer.objects.filter(order_id=order["id"], status=Offer.Status.PENDING).exists())

        # Restaurant cannot pick up.
        wrong_role = self.post(f"/api/orders/{order['id']}/status", {"status": "PICKED_UP"}, self.rest_token)
        self.assertEqual(wrong_role.status_code, 403)

    def test_roles_and_customer_isolation(self):
        order = self._order()
        other_user, other_customer = make_customer("Other")
        other_token = create_token(other_user, actor_id=other_customer.id)
        hidden = self.get(f"/api/orders/{order['id']}", other_token)
        self.assertEqual(hidden.status_code, 403)
        self.assertEqual(hidden.json()["error"]["code"], "forbidden")
        no_auth = self.get(f"/api/orders/{order['id']}")
        self.assertEqual(no_auth.status_code, 401)

    def test_rider_cannot_update_another_rider_location(self):
        other_user, other_rider = make_rider()
        other_token = create_token(other_user, actor_id=other_rider.id)
        resp = self.post(
            f"/api/riders/{self.rider.id}/location", {"lat": 12.97, "lng": 77.59}, other_token
        )
        self.assertEqual(resp.status_code, 403)

    def test_location_validation(self):
        bad = self.post(f"/api/riders/{self.rider.id}/location", {"lat": 999, "lng": 77.59}, self.rider_token)
        self.assertEqual(bad.status_code, 400)
        self.assertEqual(bad.json()["error"]["code"], "validation_error")
        good = self.post(f"/api/riders/{self.rider.id}/location", {"lat": 12.97, "lng": 77.59}, self.rider_token)
        self.assertEqual(good.status_code, 200)

    def test_cancellation_rules(self):
        order = self._order()
        # Customer can cancel a PLACED order.
        resp = self.post(f"/api/orders/{order['id']}/status", {"status": "CANCELLED"}, self.cust_token)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["status"], "CANCELLED")
        # No transitions from CANCELLED.
        again = self.post(f"/api/orders/{order['id']}/status", {"status": "ACCEPTED"}, self.rest_token)
        self.assertEqual(again.status_code, 409)

    def test_support_is_grounded_in_real_order_data(self):
        order = self._order()
        self.post(f"/api/orders/{order['id']}/status", {"status": "CANCELLED"}, self.cust_token)
        resp = self.post("/api/support/ask", {"message": "where is my order?", "order_id": order["id"]}, self.cust_token)
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertIn("CANCELLED", data["answer"])
        self.assertTrue(data["grounded"])
        self.assertTrue(any(c["tool"] == "get_order" for c in data["tool_calls"]))

        why = self.post("/api/support/ask", {"message": "why is it late?"}, self.cust_token)
        self.assertEqual(why.status_code, 200)
        self.assertEqual(why.json()["order_status"], "CANCELLED")

    def test_support_without_order_does_not_invent_status(self):
        resp = self.post("/api/support/ask", {"message": "where is my order?"}, self.cust_token)
        self.assertEqual(resp.status_code, 200)
        self.assertIsNone(resp.json()["order_status"])
        self.assertIn("could not find", resp.json()["answer"])

    def test_ops_delay_classification_requires_admin(self):
        denied = self.get("/api/ops/delay-reasons", self.cust_token)
        self.assertEqual(denied.status_code, 403)
        ok = self.get("/api/ops/delay-reasons", self.admin_token)
        self.assertEqual(ok.status_code, 200)
        self.assertIn("delays", ok.json())

    def test_openapi_docs_available(self):
        resp = self.client.get("/docs/")
        self.assertEqual(resp.status_code, 200)
        schema = self.client.get("/docs/schema/")
        self.assertEqual(schema.status_code, 200)
