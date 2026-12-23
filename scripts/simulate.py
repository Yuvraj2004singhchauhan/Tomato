"""Load simulator: 100 moving riders and 200 orders.

Usage:
  python scripts/simulate.py --base http://127.0.0.1:8000 --orders 200 --riders 100 --spread 30

It uses the eval actor hook (ENABLE_EVAL=true). Riders ping location every 5 seconds,
poll offers, accept them, and move orders to PICKED_UP and DELIVERED.
"""

import argparse
import concurrent.futures
import hashlib
import hmac
import json
import math
import random
import threading
import time
import uuid

import requests

NEAR = {"lat": 12.9716, "lng": 77.5946}
WEBHOOK_SECRET = "whsec_aiopen_r2_test"


def signed_headers(raw_body, secret=WEBHOOK_SECRET):
    ts = str(int(time.time()))
    sig = hmac.new(secret.encode(), f"{ts}.".encode() + raw_body, hashlib.sha256).hexdigest()
    return {"X-Signature": f"t={ts},v1={sig}", "Content-Type": "application/json"}


def request_json(session, method, url, token=None, body=None, headers=None, allow=(200, 201), timeout=15):
    h = dict(headers or {})
    if token:
        h["Authorization"] = f"Bearer {token}"
    for attempt in range(6):
        try:
            resp = session.request(method, url, headers=h, json=body, timeout=timeout)
        except requests.RequestException:
            time.sleep(0.3 * (attempt + 1))
            continue
        if resp.status_code in allow:
            try:
                return resp.status_code, resp.json()
            except ValueError:
                return resp.status_code, {}
        if resp.status_code == 429 or resp.status_code >= 500:
            time.sleep(0.25 * (attempt + 1))
            continue
        try:
            return resp.status_code, resp.json()
        except ValueError:
            return resp.status_code, {"raw": resp.text[:200]}
    return 0, {"error": "request failed"}


def rider_loop_v2(base, riders, stop, stats, lock):
    """Each rider moves on a circle, pings every 5s, polls offers, accepts, then completes."""
    session = requests.Session()
    rng = random.Random(42)
    phases = {r["id"]: rng.random() * math.tau for r in riders}
    active = {}  # rider_id -> list of dict(order_id, t_accept, stage)
    seen_offers = set()
    next_ping = 0.0
    while not stop.is_set():
        now = time.monotonic()
        for r in riders:
            rid, token = r["id"], r["token"]
            if now >= next_ping:
                angle = phases[rid] + now * 0.05
                request_json(
                    session, "POST", f"{base}/api/riders/{rid}/location", token,
                    {"lat": round(NEAR["lat"] + 0.012 * math.sin(angle), 6),
                     "lng": round(NEAR["lng"] + 0.012 * math.cos(angle), 6)},
                    allow=(200,),
                )
            code, data = request_json(session, "GET", f"{base}/api/riders/{rid}/offers", token)
            if code == 200:
                for offer in data.get("offers", []):
                    oid = offer["offer_id"]
                    if oid in seen_offers:
                        continue
                    seen_offers.add(oid)
                    ac_code, ac = request_json(
                        session, "POST", f"{base}/api/riders/{rid}/offers/{oid}/accept", token, {}
                    )
                    if ac_code == 200:
                        with lock:
                            stats["offers_accepted"] += 1
                            accepted_ids = stats.setdefault("_accepted_ids", set())
                            if ac["id"] in accepted_ids:
                                stats["double_assignments"] += 1
                            else:
                                accepted_ids.add(ac["id"])
                        active.setdefault(rid, []).append(
                            {"order_id": ac["id"], "t": time.monotonic(), "stage": "ACCEPTED"}
                        )
            for trip in list(active.get(rid, [])):
                elapsed = time.monotonic() - trip["t"]
                if trip["stage"] == "ACCEPTED" and elapsed >= 1.0:
                    p_code, _ = request_json(
                        session, "POST", f"{base}/api/orders/{trip['order_id']}/status", token,
                        {"status": "PICKED_UP"},
                    )
                    if p_code == 200:
                        trip["stage"] = "PICKED_UP"
                        trip["t"] = time.monotonic()
                elif trip["stage"] == "PICKED_UP" and elapsed >= 2.0:
                    d_code, _ = request_json(
                        session, "POST", f"{base}/api/orders/{trip['order_id']}/status", token,
                        {"status": "DELIVERED"},
                    )
                    if d_code == 200:
                        trip["stage"] = "DELIVERED"
                        with lock:
                            stats["delivered"] += 1
                        active[rid].remove(trip)
        if now >= next_ping:
            next_ping = now + 5.0
        time.sleep(0.5)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="http://127.0.0.1:8000")
    parser.add_argument("--orders", type=int, default=200)
    parser.add_argument("--riders", type=int, default=100)
    parser.add_argument("--restaurants", type=int, default=10)
    parser.add_argument("--spread", type=float, default=30.0, help="seconds over which to create orders")
    parser.add_argument("--capacity", type=int, default=2)
    args = parser.parse_args()
    base = args.base.rstrip("/")
    session = requests.Session()

    t_start = time.monotonic()
    code, actors = request_json(
        session, "POST", f"{base}/api/eval/actors",
        body={
            "riders": args.riders,
            "restaurants": args.restaurants,
            "customers": max(20, args.orders // 10),
            "near": NEAR,
            "rider_capacity": args.capacity,
        },
    )
    if code != 200:
        raise SystemExit(f"eval actors failed: {code} {actors}")
    riders = actors["riders"]
    restaurants = actors["restaurants"]
    customers = actors["customers"]
    print(f"created {len(riders)} riders, {len(restaurants)} restaurants, {len(customers)} customers")

    stop = threading.Event()
    lock = threading.Lock()
    stats = {"orders_created": 0, "offers_accepted": 0, "delivered": 0, "errors": 0, "double_assignments": 0}
    # Split riders across worker threads so each thread handles a slice of riders.
    slices = [riders[i::8] for i in range(8) if riders[i::8]]
    threads = [
        threading.Thread(target=rider_loop_v2, args=(base, sl, stop, stats, lock), daemon=True) for sl in slices
    ]
    for t in threads:
        t.start()

    def create_order(i):
        s = requests.Session()
        cust = customers[i % len(customers)]
        rest = restaurants[i % len(restaurants)]
        key = f"sim-{uuid.uuid4().hex}"
        total = round(random.uniform(8, 60), 2)
        headers = {"Idempotency-Key": key}
        c_code, order = request_json(
            s, "POST", f"{base}/api/orders", cust["token"],
            {"restaurant_id": rest["id"], "total": total, "items": [{"name": "Meal", "price": total}]},
            headers=headers,
        )
        if c_code not in (200, 201):
            return "create", c_code
        oid = order["id"]
        raw = json.dumps(
            {"id": f"evt-sim-{uuid.uuid4().hex}", "type": "payment.succeeded",
             "data": {"order_id": oid, "amount": total}},
            separators=(",", ":"),
        ).encode()
        # Send raw bytes so the HMAC signature matches the exact body.
        w_code, _ = do_raw_post(s, f"{base}/api/payments/webhook", raw, signed_headers(raw))
        if w_code != 200:
            return "webhook", w_code
        a_code, _ = request_json(s, "POST", f"{base}/api/orders/{oid}/status", rest["token"], {"status": "ACCEPTED"})
        if a_code != 200:
            return "accepted", a_code
        r_code, _ = request_json(s, "POST", f"{base}/api/orders/{oid}/status", rest["token"], {"status": "READY"})
        if r_code != 200:
            return "ready", r_code
        return "ok", 200

    def do_raw_post(s, url, raw, headers):
        for attempt in range(5):
            try:
                resp = s.post(url, data=raw, headers=headers, timeout=15)
            except requests.RequestException:
                time.sleep(0.3 * (attempt + 1))
                continue
            if resp.status_code == 200:
                return 200, resp.json()
            if resp.status_code == 429 or resp.status_code >= 500:
                time.sleep(0.25 * (attempt + 1))
                continue
            return resp.status_code, {}
        return 0, {}

    failures = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=16) as pool:
        futures = []
        interval = args.spread / max(1, args.orders)
        for i in range(args.orders):
            futures.append(pool.submit(create_order, i))
            if i < args.orders - 1:
                time.sleep(interval)
        for f in concurrent.futures.as_completed(futures):
            kind, code = f.result()
            if kind == "ok":
                with lock:
                    stats["orders_created"] += 1
            else:
                failures[(kind, code)] = failures.get((kind, code), 0) + 1
                with lock:
                    stats["errors"] += 1

    create_done = time.monotonic()
    print(
        f"created {stats['orders_created']}/{args.orders} orders in "
        f"{create_done - t_start:.1f}s; waiting for dispatch and delivery..."
    )
    deadline = create_done + 50
    while time.monotonic() < deadline:
        with lock:
            delivered = stats["delivered"]
            accepted = stats["offers_accepted"]
        if delivered >= stats["orders_created"] and accepted >= stats["orders_created"]:
            break
        time.sleep(1.0)
    stop.set()
    for t in threads:
        t.join(timeout=3)

    # Verify no order has more than one assigned rider via the final stats + a sample of orders is not stored here.
    elapsed = time.monotonic() - t_start
    print(json.dumps({
        "elapsed_seconds": round(elapsed, 1),
        "orders_created": stats["orders_created"],
        "offers_accepted": stats["offers_accepted"],
        "delivered": stats["delivered"],
        "double_assignments": stats["double_assignments"],
        "errors": stats["errors"],
        "failures": {f"{k[0]}:{k[1]}": v for k, v in failures.items()},
    }, indent=2))


if __name__ == "__main__":
    main()
