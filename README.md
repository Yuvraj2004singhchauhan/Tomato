# Tomato Live

Order dispatch, live rider tracking, signed payments, and grounded support for Tomato.

- **Backend:** Django 5 + Django REST Framework + PostgreSQL (SQLite fallback when no database URL is set).
- **Frontend:** React 18 + Vite single-page app served by Django at `/`.
- **Docs:** OpenAPI schema and Swagger UI at `/docs/` (`/docs/schema/` for raw schema).

## What it does

| Requirement | How it is built |
| --- | --- |
| M1 Auth and roles | JWT (`HS256`, 7-day expiry) for `customer`, `restaurant`, `rider`, `admin`. Register/login endpoints create the role profile on first signup. All API errors use one envelope: `{"error": {"code", "message", "details"}}`. Input validation is explicit in each endpoint/service. |
| M2 State machine + idempotency | `PLACED → ACCEPTED → READY → PICKED_UP → DELIVERED` plus `CANCELLED` from allowed states. Illegal moves return `409 illegal_transition`. `POST /api/orders` requires `Idempotency-Key`; same key + same body replays the original order (`200`, `Idempotent-Replayed: true`), same key + different body returns `409 idempotency_conflict`. |
| M3 Rider locations | Each ping is one indexed `UPDATE` on the rider row (`lat`, `lng`, `last_seen`, `is_online=true`). No per-ping history row. A worker sweep marks riders offline after 60 silent seconds (`RIDER_OFFLINE_SECONDS`). |
| M4 Dispatch | When an order becomes `READY`, the request only enqueues a durable `DispatchJob` row. A background worker claims jobs, finds the nearest online rider with spare capacity inside the radius (bounding box prefilter + haversine), and creates a `PENDING` offer that expires in 30s. Expired offers go to the next nearest rider. Locks and a partial unique index make this race-safe. |
| M5 Live tracking | `GET /api/orders/:id/track` is an SSE stream with rider location, status, ETA, and ETA basis. ETA recalculates when the rider pings or the status changes. |
| M6 Payments | `POST /api/payments/webhook` verifies `X-Signature: t=<unix>,v1=<hex HMAC-SHA256(secret, "<t>.<raw body>")>`, rejects malformed/forged/stale signatures with `401`, and is idempotent by event `id`. Restaurants cannot accept an unpaid order (`409 payment_required`). |
| M7 AI support | `POST /api/support/ask` is a deterministic tool-calling engine over real order data (`resolve_order`, `get_order`, `get_rider_location`, `estimate_eta`, `classify_delay`). It never invents a status. Ops delay reasons are available at `GET /api/ops/delay-reasons` (admin only). |
| G1 Integration tests | `backend/tomato/tests/` has 18 tests covering concurrent accepts, capacity races, parallel dispatch jobs, offer timeout handoff, offline detection, state machine, idempotency, webhook verification, roles, and support. |
| G2 Simulator | `scripts/simulate.py` creates moving riders and orders, pays them, accepts offers, picks up, and delivers. Tested with 100 riders and 300 orders. |
| Bonus | Surge-aware pricing (`surge_multiplier` on orders, shown in order JSON), per-user fixed-window rate limiting, and multi-order rider capacity with atomic capacity checks. |

## Architecture

```
React SPA (served at /)
        │  JSON API + SSE
        ▼
Django REST API (one deployable)
  ├─ views_*      HTTP endpoints, validation, auth
  ├─ services.py  transactions: order creation, state transitions, accepts, payments
  ├─ dispatch.py  durable queue + nearest-rider offers + expiry + offline sweep
  ├─ worker.py    embedded background thread (or `manage.py run_worker` process)
  ├─ tracking.py  SSE snapshots and ETA
  ├─ support.py   grounded tool-calling support + delay classifier
  └─ geo.py       haversine, bounding box, ETA estimate
        │
        ▼
PostgreSQL (SQLite fallback when DATABASE_URL is empty)
```

### Modules

- `backend/config/` — Django settings, URLs, WSGI/ASGI entry points.
- `backend/tomato/models.py` — `User`, `Restaurant`, `Customer`, `Rider`, `Order`, `Offer`, `IdempotencyRecord`, `PaymentEvent`, `DispatchJob`, `SupportLog`, `DelayClassification`.
- `backend/tomato/services.py` — business rules and transactions.
- `backend/tomato/dispatch.py` — queue and dispatch worker logic.
- `backend/tomato/views_*.py` — auth, orders, riders, payments, support/ops, eval hooks, frontend.
- `frontend/` — React + Vite source. `npm run build` writes `backend/frontend_dist/`.
- `scripts/e2e_smoke.py` — end-to-end API smoke test.
- `scripts/simulate.py` — load simulator.

## Local setup

Requirements: Python 3.11+, Node 18+, PostgreSQL 14+ (Docker is fine).

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate  |  Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt

# Start Postgres (example with Docker):
# docker run --name tomato-postgres -e POSTGRES_PASSWORD=postgres -p 5433:5432 -d postgres:16
# docker exec tomato-postgres createdb -U postgres tomato_live
cp .env.example .env
# Set DATABASE_URL in .env (default points at 127.0.0.1:5433/tomato_live).
# If no DATABASE_URL is set, SQLite is used under DATA_DIR.

cd backend
../.venv/Scripts/python manage.py migrate        # Linux/macOS: python manage.py migrate
../.venv/Scripts/python manage.py runserver 127.0.0.1:8000
```

Frontend build:

```bash
cd frontend
npm install
npm run build          # outputs backend/frontend_dist
```

Open `http://127.0.0.1:8000/` for the React app and `http://127.0.0.1:8000/docs/` for API docs.

The **Start live demo** button on the landing page calls `/api/eval/actors` and creates 1 customer, 1 restaurant, and 2 riders. Use the actor switch in the top bar to move through customer → restaurant → rider and watch the same order live.

Optional admin account:

```bash
cd backend
python manage.py create_admin --email admin@tomato.local --password admin12345
```

## Environment variables

| Variable | Default | Purpose |
| --- | --- | --- |
| `DEBUG` | `true` | Django debug mode. Set `false` in production. |
| `SECRET_KEY` | dev value | Django secret. |
| `DATABASE_URL` | empty | Postgres URL. Empty means SQLite under `DATA_DIR`. |
| `DATA_DIR` | `backend/` | Persistent data directory (SQLite file on managed hosting). |
| `JWT_SECRET` | `SECRET_KEY` | JWT signing key. |
| `JWT_TTL_SECONDS` | `604800` | Token lifetime. |
| `ENABLE_EVAL` | `true` | Enables `/api/eval/*` test/demo hooks. |
| `PAYMENT_WEBHOOK_SECRET` | `whsec_aiopen_r2_test` | HMAC secret for `X-Signature`. |
| `PAYMENT_WEBHOOK_TOLERANCE_SECONDS` | `300` | Max clock skew for webhook timestamp. |
| `OFFER_TIMEOUT_SECONDS` | `30` | Offer accept window. |
| `OFFER_RETRY_COOLDOWN_SECONDS` | `30` | Wait before an order can be offered again to a rider whose offer expired. |
| `RIDER_OFFLINE_SECONDS` | `60` | Silence before a rider is offline. |
| `DISPATCH_RADIUS_METERS` | `10000` | Max rider-to-restaurant radius. |
| `DISPATCH_RETRY_SECONDS` | `1.5` | Retry delay when no rider is available. |
| `RUN_EMBEDDED_WORKER` | `true` | Start the dispatch worker thread inside the web process. |
| `WORKER_POLL_SECONDS` | `0.25` | Queue poll interval. |
| `SLA_PICKUP_SECONDS` / `SLA_DELIVERY_SECONDS` | `900` / `2700` | Delay classification SLAs. |
| `ADMIN_EMAIL` / `ADMIN_PASSWORD` | empty | Used by `create_admin`. |
| `VITE_API_BASE_URL` | empty | Frontend build variable. Backend origin for the React app when it is hosted separately (for example the Render URL on Vercel). Empty means same origin. |

## API contract

Base path: `/api`. All authenticated calls use `Authorization: Bearer <jwt>` (the SSE route also accepts `?token=<jwt>` because `EventSource` cannot set headers).

### Auth

- `POST /api/auth/register` — body: `email`, `password`, `role` (`customer` | `restaurant` | `rider`), optional `name`, `lat`, `lng`, `restaurant_name`, `capacity`. Returns `{token, user, actor_id}`.
- `POST /api/auth/login` — body: `email`, `password`. Returns `{token, user}`.
- `GET /api/auth/me` — current user and role profile.

### Restaurants and orders

- `GET /api/restaurants` — public list of restaurants for client order forms.
- `POST /api/orders` (customer JWT, required `Idempotency-Key` header)
  - body: `restaurant_id`, optional `total`, `items` (`[{name, price, qty}]`), `notes`, `delivery_lat`, `delivery_lng`.
  - returns `201` with order JSON (`200` on idempotent replay).
- `GET /api/orders` — role-scoped list (customer's orders, restaurant's orders, rider's assigned orders, or all for admin).
- `GET /api/orders/:id` — order JSON; only customer, owning restaurant, assigned rider, or admin can view it.
- `POST /api/orders/:id/status` — body: `{status}`.
  - Restaurant: `PLACED → ACCEPTED → READY`.
  - Assigned rider: `READY → PICKED_UP → DELIVERED`.
  - Cancellation: admin at any non-terminal state; restaurant in `PLACED`/`ACCEPTED`/`READY`; customer in `PLACED`/`ACCEPTED` only before a rider is assigned.
- `GET /api/orders/:id/track` — **SSE** stream, see below.

### Rider

- `GET /api/riders/me` — rider profile and online state.
- `POST /api/riders/:id/location` — body `{lat, lng}` (validated ranges). Must be the rider's own id (or admin). Returns `{ok, rider_id, lat, lng, last_seen, online}`.
- `GET /api/riders/:id/offers` — pending, non-expired offers for this rider:
  ```json
  {"offers": [{"offer_id": "...", "order_id": "...", "expires_in_seconds": 24, ...}]}
  ```
- `POST /api/riders/:id/offers/:offerId/accept` — atomically accept. Returns the assigned order JSON at root plus `order` and `offer` keys.

### Payments

`POST /api/payments/webhook` — no auth; requires header:

```
X-Signature: t=<unix seconds>,v1=<hex HMAC-SHA256(secret, "<t>.<raw body>")>
```

Body:

```json
{"id": "evt_123", "type": "payment.succeeded", "data": {"order_id": "<uuid>", "amount": 25.0}}
```

- Invalid, missing, malformed, or stale (>300s) signature: `401`.
- First valid `payment.succeeded` for an order: marks `payment_status = "paid"` and returns `200`.
- Replay of the same event `id`: `200` with `"duplicate": true`; nothing changes.

### Support and ops

- `POST /api/support/ask` — auth required. Body: `{"message": "where is my order?" | "why is it late?", "order_id": "<uuid optional>"}`. Returns `{answer, grounded, order_id, order_status, tool_calls, delay, ...}`. If no order can be resolved, the answer says so and `order_status` is `null`; it does not guess.
- `GET /api/ops/delay-reasons` (admin) — body list under `delays`, with `summary`, `count`, `late_count`. Query params: `status`, `late_only`, `limit`.

### Eval hooks

Enabled when `ENABLE_EVAL=true` (default). Keep these exact contracts for automated tests.

- `POST /api/eval/actors`

  Request:
  ```json
  {"riders": 3, "restaurants": 1, "customers": 2, "near": {"lat": 12.9716, "lng": 77.5946}, "rider_capacity": 2}
  ```

  Response:
  ```json
  {
    "riders": [{"id": "...", "token": "...", "capacity": 2}],
    "restaurants": [{"id": "...", "token": "..."}],
    "customers": [{"id": "...", "token": "..."}]
  }
  ```

  Each call isolates a new scenario: previous unfinished eval orders are cancelled, old pending offers are superseded, and prior eval riders are marked offline until they ping again. This prevents an old test scenario from stealing offers from a new one.

- `GET /api/riders/:id/offers` — `{"offers": [{"offer_id", "order_id", ...}]}`.
- `POST /api/payments/webhook` — secret configured as `PAYMENT_WEBHOOK_SECRET` (default `whsec_aiopen_r2_test`).
- `POST /api/eval/pay` — demo-only helper (same env flag) that marks an order paid through the payment service. The React demo uses it; automated tests should use the signed webhook.

### Error format

```json
{"error": {"code": "payment_required", "message": "The order cannot be accepted before payment succeeds.", "details": {"payment_status": "pending"}}}
```

Common codes: `validation_error`, `not_authenticated`, `forbidden`, `not_found`, `idempotency_key_required`, `idempotency_conflict`, `payment_required`, `illegal_transition`, `cancellation_not_allowed`, `offer_not_pending`, `offer_expired`, `rider_capacity_full`, `invalid_signature`, `rate_limited`.

## SSE tracking

Request: `GET /api/orders/:id/track` with `Authorization: Bearer <token>` or `?token=<jwt>`.

Response headers: `Content-Type: text/event-stream`, `Cache-Control: no-cache, no-transform`, `X-Accel-Buffering: no`.

The server polls the order snapshot every 0.5s and emits a default `data:` event only when meaningful data changes (status, payment status, total, rider, rider location, ETA, ETA basis). It sends a `: ping` comment every 10s when idle. When the order becomes `DELIVERED` or `CANCELLED`, it sends `event: done` and closes the stream.

Example event:

```
data: {"event":"order_update","order_id":"...","status":"PICKED_UP","payment_status":"paid","total":25.0,"rider_id":"...","rider":{"id":"...","name":"Eval Rider 0","lat":12.97,"lng":77.59,"last_seen":"...","online":true,"capacity":2},"rider_location":{"lat":12.97,"lng":77.59,"last_seen":"..."},"eta_seconds":420,"eta_minutes":7.0,"eta_at":"...","eta_basis":"rider_to_restaurant_to_customer","restaurant":{...},"destination":{"lat":...,"lng":...},"timestamp":"..."}
```

ETA calculation: when no rider is assigned, distance from restaurant to customer at `RIDER_SPEED_MPS`; with a rider, before pickup it is rider→restaurant plus restaurant→customer; after pickup it is rider→customer. Vertical time uses `RIDER_VERTICAL_MPS` (stairs/handoff).

## Concurrency and dispatch design (walkthrough notes)

### How double assignment is prevented

1. **One pending offer per order** — a partial unique index on `Offer(order)` where `status = 'pending'` makes two live offers for one order impossible at the database level.
2. **Dispatch job locking** — the worker claims jobs atomically and takes a row lock on the order while creating an offer. If an offer already exists or the order already has a rider, the job stops.
3. **Accept transaction locks** — `accept_offer` locks the **rider** row, then the **offer** row, then re-checks the **order** under lock. The offer must still be `pending` and unexpired, the order must still be `READY` with no rider, and the rider's active-load count must be below capacity before the accept commits. The offer status update and order assignment happen in one transaction.
4. **Capacity race** — two concurrent accepts by the same rider serialize on the rider row lock, so the second sees the updated load and gets `409 rider_capacity_full` when capacity is reached.

### What happens if a rider accepts after the timeout

- Accept checks `expires_at` under the offer row lock. If the offer is past its deadline, the accept is rejected with `409 offer_expired`, the offer is marked `expired`, no rider is assigned, and a new dispatch job is queued to offer the order to the next rider.
- The worker's expiry sweep also marks overdue pending offers `expired` and requeues dispatch. The database update is conditional on `status='pending'`, so an accepted offer cannot be expired afterwards and an expired offer cannot be accepted afterwards.

### How location writes scale

- A ping is one `UPDATE tomato_rider SET lat=..., lng=..., last_seen=..., is_online=true WHERE id=...` using the primary key. No insert, no history write, no lock held past the statement.
- Offline detection is one indexed sweep: `UPDATE ... WHERE is_online=true AND last_seen < now-60s`.
- Nearest-rider lookup uses an indexed bounding box on `(is_online, lat, lng)` then haversine in Python. This is efficient for city-scale rider counts and has no PostGIS dependency. For larger scale the same `RiderLocation` interface can move to Redis GEO or PostGIS with the same dispatch contract.

## Verification (run locally)

```bash
# Integration tests (18)
cd backend
../.venv/Scripts/python manage.py test tomato.tests -v 1

# End-to-end API smoke (server must be running)
../.venv/Scripts/python scripts/e2e_smoke.py http://127.0.0.1:8000

# Simulator: 200 orders, 100 riders over 30s
../.venv/Scripts/python scripts/simulate.py --base http://127.0.0.1:8000 --orders 200 --riders 100 --spread 30

# Larger run: 300 orders, 100 riders over 60s
../.venv/Scripts/python scripts/simulate.py --base http://127.0.0.1:8000 --orders 300 --riders 100 --spread 60
```

Latest local results:

- `manage.py test tomato.tests`: **18 tests OK**.
- `scripts/e2e_smoke.py`: **ALL E2E CHECKS PASSED**, including concurrent accept race (one `200`, one `409`), SSE ETA update after a rider ping, forged/stale webhook rejection, replay idempotency, and grounded support answers.
- Simulator 200 orders / 100 riders: **200 created, 200 accepted, 200 delivered, 0 errors, 0 double assignments** in about 39s.
- Simulator 300 orders / 100 riders over 60s: **300 created, 300 accepted, 300 delivered, 0 errors, 0 double assignments** in 79.5s.
- React UI flow checked in headless Chrome: demo start → place order → demo pay → restaurant accept/ready → rider accept/pickup/deliver → live map → support question, with no console errors.

## Frontend

The React app has role dashboards:

- **Customer:** place orders, pay in demo mode, watch the live map + ETA over SSE, cancel before assignment, ask the support assistant.
- **Restaurant:** see incoming orders, accept, mark ready, cancel.
- **Rider:** receive live offers with expiry countdown, accept, auto-drive demo mode (moves the rider and pings location so customers see live ETA changes), mark picked up and delivered.
- **Admin:** see ops delay classification summary.
- **Demo mode:** one click creates actors and lets you switch between Customer, Restaurant, Rider 1, and Rider 2 in the top bar to walk through one order.

## Deployment on Render and Vercel

The repo is ready for two hosts:

- **Render** runs the Django API + dispatch worker + Postgres (`main.py`, `render.yaml`).
- **Vercel** runs the React static site (`frontend/`, `frontend/vercel.json`).

### 1. Backend on Render

1. Push this repo to GitHub.
2. In Render: **New → Blueprint**, pick the repo. Render reads `render.yaml` and creates the web service `tomato-live-api` and the Postgres database `tomato-live-db`.
3. The blueprint sets `DATABASE_URL` from the database and generates `SECRET_KEY` and `JWT_SECRET`. It also sets `ENABLE_EVAL=true` and `PAYMENT_WEBHOOK_SECRET=whsec_aiopen_r2_test`.
4. When the deploy finishes, note the URL, for example `https://tomato-live-api.onrender.com`. Check `https://tomato-live-api.onrender.com/api/health`.

What `main.py` does on Linux: run migrations, then start gunicorn with `--workers 1 --threads 64 --timeout 0`. Threads let SSE streams stay open. One embedded worker thread runs the dispatch queue. If you prefer a manual service instead of the blueprint, use:

- Build command: `pip install -r requirements.txt`
- Start command: `python main.py`
- Health check path: `/api/health`
- Environment: `DATABASE_URL` (Render Postgres internal URL), `DEBUG=false`, `SECRET_KEY`, `ENABLE_EVAL=true`, `PAYMENT_WEBHOOK_SECRET=whsec_aiopen_r2_test`, `PYTHON_VERSION=3.12.6`

Render free web services sleep after inactivity and restart on the next request. The first request can take a few seconds.

### 2. Frontend on Vercel

1. In Vercel: **Add New → Project**, pick the same repo.
2. Set **Root Directory** to `frontend`. Vercel reads `frontend/vercel.json` (`npm run build`, output `dist`).
3. Add an environment variable for Production and Preview: `VITE_API_BASE_URL=https://tomato-live-api.onrender.com` (your Render URL, no trailing slash).
4. Deploy. The app uses this origin for all API calls, SSE tracking, and the API docs link. CORS is open on the backend, so the browser can call Render directly.

When Vercel builds the app, Vite sets `base` to `/` and writes to `frontend/dist`. Other builds keep `/static/` and write to `backend/frontend_dist` for Django-served use.

### Single-host option

You can also skip Vercel and let Render serve everything. `backend/frontend_dist/` contains the prebuilt React app. Open the Render URL root: the React app loads at `/` and API docs at `/docs/`.

### Verification on a deployed URL

```bash
.venv/Scripts/python scripts/e2e_smoke.py https://tomato-live-api.onrender.com
```

This checks health, idempotent orders, payment webhook signatures, the accept race, SSE ETA updates, state machine, and support answers.
