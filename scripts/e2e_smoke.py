"""End-to-end smoke test against a running Tomato Live server.

Usage: python scripts/e2e_smoke.py http://127.0.0.1:8000
"""

import hashlib
import hmac
import json
import sys
import threading
import time
import uuid

import requests

BASE = (sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000").rstrip("/")
SECRET = "whsec_aiopen_r2_test"


def headers(token):
    h = {"Content-Type": "application/json"}
    if token:
        h["Authorization"] = f"Bearer {token}"
    return h


def sign(body_bytes, ts=None):
    ts = str(int(time.time()) if ts is None else ts)
    signed = f"{ts}.".encode() + body_bytes
    sig = hmac.new(SECRET.encode(), signed, hashlib.sha256).hexdigest()
    return ts, sig


def post(path, body=None, token=None, extra=None):
    h = headers(token)
    if extra:
        h.update(extra)
    raw = json.dumps(body if body is not None else {}).encode()
    r = requests.post(BASE + path, data=raw, headers=h, timeout=20)
    try:
        return r.status_code, r.json()
    except Exception:
        return r.status_code, r.text


def get(path, token=None):
    r = requests.get(BASE + path, headers=headers(token), timeout=20)
    try:
        return r.status_code, r.json()
    except Exception:
        return r.status_code, r.text


def send_webhook(event_id, order_id, amount, ts=None, secret=SECRET, sig_override=None):
    payload = {
        "id": event_id,
        "type": "payment.succeeded",
        "data": {"order_id": order_id, "amount": amount},
    }
    raw = json.dumps(payload, separators=(",", ":")).encode()
    ts = str(int(time.time()) if ts is None else ts)
    signed = f"{ts}.".encode() + raw
    sig = sig_override or hmac.new(secret.encode(), signed, hashlib.sha256).hexdigest()
    r = requests.post(
        BASE + "/api/payments/webhook",
        data=raw,
        headers={"Content-Type": "application/json", "X-Signature": f"t={ts},v1={sig}"},
        timeout=20,
    )
    try:
        return r.status_code, r.json()
    except Exception:
        return r.status_code, r.text


def main():
    print("health:", get("/api/health"))
    code, actors = post(
        "/api/eval/actors",
        {"riders": 3, "restaurants": 1, "customers": 1, "near": {"lat": 12.9716, "lng": 77.5946}, "rider_capacity": 2},
    )
    assert code == 200, (code, actors)
    rider = actors["riders"][0]
    restaurant = actors["restaurants"][0]
    customer = actors["customers"][0]
    print("actors:", len(actors["riders"]), len(actors["restaurants"]), len(actors["customers"]))

    # Idempotent order creation.
    key = str(uuid.uuid4())
    body = {"restaurant_id": restaurant["id"], "items": [{"name": "Pizza", "price": 12.5, "quantity": 2}]}
    code1, order1 = post("/api/orders", body, customer["token"], {"Idempotency-Key": key})
    code2, order2 = post("/api/orders", body, customer["token"], {"Idempotency-Key": key})
    assert code1 == 201 and code2 == 200 and order1["id"] == order2["id"], (code1, code2, order1, order2)
    assert order1["status"] == "PLACED" and order1["total"] == 25.0, order1
    print("idempotency: ok", order1["id"], order1["total"])
    order_id = order1["id"]

    code, err = post("/api/orders", body, customer["token"])
    assert code == 400 and "error" in err, (code, err)

    # Payment must happen before ACCEPTED.
    code, err = post(f"/api/orders/{order_id}/status", {"status": "ACCEPTED"}, restaurant["token"])
    assert code == 409 and err["error"]["code"] == "payment_required", (code, err)
    print("payment gate: ok")

    # Forged webhook rejected.
    code, err = send_webhook("evt-" + uuid.uuid4().hex, order_id, 25.0, secret="wrong")
    assert code == 401, (code, err)
    code, err = send_webhook("evt-" + uuid.uuid4().hex, order_id, 25.0, ts=int(time.time()) - 9999)
    assert code == 401, (code, err)
    print("forged webhook: rejected")

    event_id = "evt-" + uuid.uuid4().hex
    code, paid = send_webhook(event_id, order_id, 25.0)
    assert code == 200 and paid["payment_status"] == "paid", (code, paid)
    code, replay = send_webhook(event_id, order_id, 25.0)
    assert code == 200 and replay["duplicate"] is True, (code, replay)
    print("valid + replay webhook: ok")

    # Restaurant accepts and marks ready.
    code, o = post(f"/api/orders/{order_id}/status", {"status": "ACCEPTED"}, restaurant["token"])
    assert code == 200 and o["status"] == "ACCEPTED", (code, o)
    code, o = post(f"/api/orders/{order_id}/status", {"status": "READY"}, restaurant["token"])
    assert code == 200 and o["status"] == "READY", (code, o)
    print("accepted -> READY ok")

    # Wait for dispatch offer.
    offer = None
    deadline = time.time() + 10
    while time.time() < deadline and not offer:
        for r in actors["riders"]:
            code, data = get(f"/api/riders/{r['id']}/offers", r["token"])
            if code == 200 and data.get("offers"):
                offer = (r, data["offers"][0])
                break
        time.sleep(0.3)
    assert offer, "no offer was created"
    r, off = offer
    print("offer:", off["offer_id"], "rider", r["id"])

    # Teeny race: same offer accepted twice, only first wins.
    results = []

    def do_accept():
        results.append(post(f"/api/riders/{r['id']}/offers/{off['offer_id']}/accept", {}, r["token"]))

    threads = [threading.Thread(target=do_accept) for _ in range(2)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    codes = sorted(x[0] for x in results)
    assert codes == [200, 409], results
    accepted = [x[1] for x in results if x[0] == 200][0]
    assert accepted["rider_id"] == r["id"] and accepted["status"] == "READY", accepted
    print("accept race: one winner ok")

    # SSE tracking: first event, then move rider and check ETA changes.
    events = []
    sse_done = threading.Event()

    def read_sse():
        try:
            with requests.get(
                f"{BASE}/api/orders/{order_id}/track?token={customer['token']}", stream=True, timeout=30
            ) as resp:
                for line in resp.iter_lines(chunk_size=1, decode_unicode=True):
                    if line and line.startswith("data:"):
                        payload = line[5:].strip()
                        if payload == '{"done":true}':
                            break
                        events.append(json.loads(payload))
                        if len(events) >= 2:
                            break
        except Exception as exc:
            events.append({"error": str(exc)})
        finally:
            sse_done.set()

    t = threading.Thread(target=read_sse, daemon=True)
    t.start()
    time.sleep(1.5)
    # Move rider to customer location area.
    code, loc = post(f"/api/riders/{r['id']}/location", {"lat": 12.972, "lng": 77.594}, r["token"])
    assert code == 200, (code, loc)
    time.sleep(2.5)
    assert len(events) >= 2, events
    eta_before = events[0]["eta_seconds"]
    eta_after = events[1]["eta_seconds"]
    assert eta_after != eta_before, (events[0], events[1])
    print("SSE ETA update:", eta_before, "->", eta_after, "status", events[-1]["status"])

    # Pickup and deliver.
    code, o = post(f"/api/orders/{order_id}/status", {"status": "PICKED_UP"}, r["token"])
    assert code == 200 and o["status"] == "PICKED_UP", (code, o)
    code, o = post(f"/api/orders/{order_id}/status", {"status": "DELIVERED"}, r["token"])
    assert code == 200 and o["status"] == "DELIVERED", (code, o)
    code, err = post(f"/api/orders/{order_id}/status", {"status": "PICKED_UP"}, r["token"])
    assert code == 409 and err["error"]["code"] == "illegal_transition", (code, err)
    print("state machine + illegal transition ok")

    # Support: where and why.
    code, ans = post("/api/support/ask", {"message": "where is my order?", "order_id": order_id}, customer["token"])
    assert code == 200 and "DELIVERED" in ans["answer"], (code, ans)
    code, ans2 = post("/api/support/ask", {"message": "why is it late?", "order_id": order_id}, customer["token"])
    assert code == 200 and ans2["grounded"] and ans2["order_status"] == "DELIVERED", (code, ans2)
    print("support where:", ans["answer"])
    print("support why:", ans2["answer"])

    print("ALL E2E CHECKS PASSED")


if __name__ == "__main__":
    main()
