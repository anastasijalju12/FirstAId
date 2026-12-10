# FirstAId

Inventory and early procurement planning for medicines and medical equipment. It records stock by location and batch, keeps a full movement history, forecasts consumption through a pluggable ML component and turns forecasts into purchase or transfer recommendations that a person accepts, modifies or rejects.

> All demo data is synthetic. Forecasts and recommendations come from person 2's ML service (the `ml` container). The built-in mock is only a fallback (`.\start.ps1 -MockML`); its results are marked **SIMULATED** and are arithmetic, not predictions.

## Contents

```
backend/    FastAPI + SQLAlchemy 2 + Alembic (Python 3.12)
frontend/   React 19 + TypeScript + Vite + Tailwind + Recharts
docs/       SPEC.md (requirements), DECISIONS.md (design decisions), ML_CONTRACT.md (backend <-> ML JSON contract)
ml-service/  person 2's ML service (forecasting model, decision engine; origin in ml-service/UPSTREAM.md) and its Docker build
docker-compose.yml   PostgreSQL + backend + frontend + ML service in containers; start.ps1 / start.sh start them
docker-compose.mock.yml   fallback without the ML service (start.ps1 -MockML): simulated planning
```

## Quick start

Needs Docker Desktop (tested with engine 29.10, Compose v5.8, on Windows 10) and git. Everything, the ML service included, is in this repository:

```powershell
git clone <this repository> FirstAId
cd FirstAId
.\start.ps1          # Windows (PowerShell)
```

On Linux or macOS: `./start.sh`. The first start builds the images, which includes downloading the ML service's pinned packages and model (about 1 GB). It then loads the demo data. This takes several minutes. Later starts take seconds.

## Run with Docker

The script:

1. Creates `.env` if it is missing and fills in any secrets that are missing with random values: the database password, `JWT_SECRET`, and the demo passwords. It never prints them.
2. Runs `docker compose up -d --build`.
3. Waits until the app answers, then opens **http://localhost:8080**.

If `.env` is filled in, `docker compose up -d --build` alone does the same.

- **Containers:** `db` (PostgreSQL 16, data in the `pgdata` volume, no published port), `ml` (the ML service, not published), `backend` (FastAPI, not published), and `frontend` (nginx serving the web app and forwarding `/api` to the backend on the same address, so the sign-in cookie works).
- **First start:** applies all migrations. With `SEED_DEMO=true` and an empty database, it loads the synthetic demo data and the demo users: `admin@firstaid.example` plus one local user per location, with passwords `SEED_DEMO_ADMIN_PASSWORD` / `SEED_DEMO_LOCAL_PASSWORD` in `.env`. Later starts only migrate; they never re-seed.
- **For real use:** set `SEED_DEMO=false` and either `FIRST_ADMIN_EMAIL` / `FIRST_ADMIN_PASSWORD`, or run `docker compose run --rm backend python -m app.cli create-admin`.
- **The daily 06:00 refresh** runs inside the backend container. If the containers were off at 06:00, it runs once when they start.
- **Stop:** `docker compose down`. The data is kept. `docker compose down -v` also deletes the database volume.
- **Logs:** `docker compose logs -f backend`. Status: `docker compose ps`.
- **Other settings:** see `.env.example`, for example `WEB_PORT`, `ML_THREADS`, `APP_TIMEZONE`, `DAILY_REFRESH_TIME`, and `COOKIE_SECURE=true` behind HTTPS.

The containers use their own database. A local PostgreSQL and the local development setup below are not affected and can run at the same time (on ports 8000 and 5173).

### The ML service (default)

The `ml` container runs person 2's ML service from `ml-service/`: the `amazon/chronos-bolt-tiny` model and their decision engine, with contract 2.0. The code was copied into this repository from their branch `contract-v2` ([ml-service/UPSTREAM.md](ml-service/UPSTREAM.md)) and is maintained here from now on. Everything is pinned: the model revision and SHA-256, and the dependency hashes. The image build downloads them; internet is needed only then.

If HTTPS inside Docker is blocked (for example by an antivirus that inspects it), run `python ml-service\docker\vendor.py` once on the host. It downloads and verifies the same inputs into `ml-service\vendor` (~400 MB). The build then uses those and needs no network.

- **Forecasts** come from the model, calibrated per planning policy (safety stock, reorder point).
- **Recommendations** come from their decision engine. Nothing is marked simulated.
- Resource/location pairs without a complete planning policy get a forecast only and no order recommendation, with a warning.

Details, tests and measured timings are in [ml-service/docker/README.md](ml-service/docker/README.md). (`-WithML`, used before, is still accepted and changes nothing.)

### Fallback without the ML service

```powershell
.\start.ps1 -MockML
```

This starts the app without the `ml` container (`docker-compose.mock.yml`). Forecasts and recommendations then come from the built-in mock: fixed rules, every result marked **SIMULATED**. Use it only when the ML service cannot run. `.\start.ps1` switches back. After that, the first daily check redoes a daily run that the mock made the same day, so simulated recommendations and the mock's ML alerts are replaced. Older history made in this mode stays marked SIMULATED.

## Run locally for development (tested on Windows 10)

### Prerequisites

- PostgreSQL 16 running on `localhost:5432`
- Python 3.12
- Node.js 24 or newer (tested with 26)

### 1. Databases

Create a role and two databases. `firstaid_test` is wiped by the test suite, so never point it at real data.

```sql
CREATE ROLE firstaid LOGIN PASSWORD 'choose-a-password';
CREATE DATABASE firstaid OWNER firstaid;
CREATE DATABASE firstaid_test OWNER firstaid;
```

### 2. Backend

```powershell
cd backend
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements-dev.txt
copy .env.example .env      # then set the password in DATABASE_URL and TEST_DATABASE_URL, and JWT_SECRET
.venv\Scripts\python -m alembic upgrade head
.venv\Scripts\python -m app.seed --reset      # synthetic demo data (210 days of history, synthetic planning policies)
.venv\Scripts\python -m app.cli create-admin  # first administrator; asks for the password
docker compose run -d --rm -p 127.0.0.1:8001:8001 --name firstaid-ml-dev ml   # the ML service on :8001 (from the project folder)
.venv\Scripts\python -m uvicorn app.main:app --port 8000
```

Without the ML service, set `ML_CLIENT=mock` in `backend/.env` (simulated planning, marked SIMULATED).

### Users and sign-in

Everyone signs in; there is no self-registration. Administrators create other users on the **Users** page.

- **Administrator**: everything (all locations, planning, suppliers and prices, purchase orders, order request approval, users).
- **Local user**: one location only. Sees its stock, history, alerts, deliveries and order requests; records consumption and adjustments, receives deliveries, acknowledges alerts and sends order requests to the administrators. No transfers, prices, forecasts, recommendations or other locations.

Other commands: `python -m app.cli list-users`, and `python -m app.cli create-demo-users`. The demo command (also run by the seed) creates `admin@firstaid.example` plus one local user per location (e.g. `surgery.ward@firstaid.example`), but only when `SEED_DEMO_ADMIN_PASSWORD` and `SEED_DEMO_LOCAL_PASSWORD` are set in `backend/.env`. The passwords live only there.

The API is at http://localhost:8000/api/v1. Interactive docs are at http://localhost:8000/docs, and the health check is at `/health`.

`python -m app.seed --reset` empties all tables and rebuilds the demo data through the same services the API uses. Run it any time you want a clean demo.

### The demo data

The seed simulates 210 days of a synthetic health centre, day by day: a central pharmacy warehouse that buys from three suppliers and tops up two ward stores twice a week, daily consumption recorded by each ward's user, a winter rise for respiratory medicines and one week of high infusion use. It is built so that each feature has one clear example and the lists stay short:

- **The ML service** (asked at the end through the normal daily refresh) should propose a purchase of Amoxicillin for the Emergency Department (winter demand, the last order was not placed) and a transfer of Ceftriaxone from central to the Surgery Ward (it keeps a small stock; the plan adds a purchase for the rest). It should raise a predicted-shortage alert for each. The other pairs need no action.
- **Rule alerts:** an expired batch of Paracetamol at the Emergency Department (try "Write off"), an Ibuprofen batch expiring in 12 days, and a delayed infusion pump delivery.
- **History:**
  - an earlier ML purchase that was accepted and received (completed), and an ML transfer that was rejected with a reason;
  - order requests: one approved and delivered, one rejected, one waiting for an administrator;
  - an expired batch written off, a stock count correction, a partially received purchase order and deliveries in transit.

The ML outputs need the ML service. Without it, the seed makes none and the daily refresh makes them later. Measured with the real ML service: 5 open alerts and 3 pending recommendations; the seed takes about 1.5 minutes.

### 3. Frontend

```powershell
cd frontend
npm install
npm run dev
```

Open http://localhost:5173. The dev server forwards `/api` to `http://localhost:8000`. To use another backend address, set `VITE_API_PROXY_TARGET`.

### Tests

```powershell
cd backend
.venv\Scripts\python -m pytest
cd ..\frontend
npm run build      # type-checks and builds
```

The backend tests run against `TEST_DATABASE_URL`. They cover:

- stock operations and ledger consistency, including concurrent updates;
- procurement and receipts;
- the ML contract (mock and HTTP client);
- recommendations and alerts;
- the end-to-end acceptance scenario (`tests/test_acceptance.py`) for a medicine and for a piece of equipment;
- a check that every API call in the frontend matches a backend route (`tests/test_frontend_contract.py`);
- sign-in, session expiry and login throttling; a sweep that every route requires a session; what a local user may and may not see or do (`tests/test_auth.py`, `tests/test_access.py`);
- order requests, including two admins approving at the same moment, notifications, and version conflicts (`tests/test_requests.py`, `tests/test_versions.py`).

## Configuration

All settings come from environment variables or `backend/.env`; see `backend/.env.example`. Never commit `.env` files.

| Variable | Meaning |
|---|---|
| `DATABASE_URL` | PostgreSQL connection (`postgresql+psycopg://...`) |
| `TEST_DATABASE_URL` | Database used and wiped by pytest; its name must contain `test` |
| `APP_ENV` | `development`, `test` or `production` |
| `ML_CLIENT` | `http` (default: the ML service at `ML_SERVICE_URL`) or `mock` (fallback, simulated results) |
| `ML_SERVICE_URL`, `ML_TIMEOUT_SECONDS` | Address (default `http://localhost:8001`) and timeout of the ML service |
| `ML_OPTIMIZE_CLIENT` | `same` (default), or `mock` to keep optimization simulated while forecasts come from the ML service |
| `ML_SCHEMA_VERSION` | ML contract version sent: `2.0` (default: planning policy, calibration, donor forecasts) or `1.0` |
| `EXPIRY_WARNING_DAYS` | How early "expiring soon" alerts are raised (default 30) |
| `CURRENCY` | Currency label for stock value (default RSD) |
| `DAILY_REFRESH_ENABLED` | Run "refresh all recommendations" automatically every day (default true) |
| `DAILY_REFRESH_TIME` | Local time of the daily run, HH:MM (default 06:00) |
| `APP_TIMEZONE` | Time zone for the daily run (default Europe/Belgrade) |
| `CORS_ORIGINS` | Allowed frontend origins |
| `JWT_SECRET` | Secret that signs the session cookie, at least 32 characters (required in production; generate one with `python -c "import secrets; print(secrets.token_urlsafe(48))"`) |
| `SESSION_HOURS` | How long a sign-in lasts (default 8) |
| `COOKIE_SECURE` | `true` when the app is served over HTTPS (default false for local use) |
| `SEED_DEMO_ADMIN_PASSWORD`, `SEED_DEMO_LOCAL_PASSWORD` | Optional: create demo users with these passwords |

In `production` the mock is refused unless `ALLOW_MOCK_ML_IN_PRODUCTION=true`.

## Connecting a real ML component

The backend talks to ML only through `MLClient` (`backend/app/integrations/ml_client.py`). The real service has to implement two JSON endpoints, `POST {ML_SERVICE_URL}/ml/forecast` and `POST {ML_SERVICE_URL}/ml/optimize`. Both are described in `docs/ML_CONTRACT.md`, versions 1.0 and 2.0, with example payloads that the tests validate. Then set `ML_CLIENT=http` and `ML_SERVICE_URL`. Nothing else changes: results are stored with the model name and version, `request_id` and `is_simulated=false`.

Contract 2.0 has its own setting, `ML_SCHEMA_VERSION=2.0`. It adds:

- the cutoff and the **planning policy** of each resource and location (the admin page **Planning policies**);
- the daily forecast with its calibration (safety stock, reorder point), stored per run in `forecast_runs`;
- donor forecasts made at the same cutoff;
- purchase proposals **without** a supplier: the user picks one when accepting, from the current offers with cost and lead time.

## How the main flow works

1. **Receipt.** A receipt creates the batch (medicines need a batch number and expiry date; equipment is counted by quantity) and increases the balance. It also writes a stock movement in the same transaction.
2. **Consumption.** Consumption takes from the batch that expires first (or from a chosen batch). Stock can never go negative.
3. **Forecast.** Generating a forecast sends the consumption history up to the **planning cutoff** to the ML component and stores the 7/14/30-day results. The cutoff is the last completed day, yesterday. Stock is also taken as at the end of that day, and deliveries that should already have arrived are flagged as overdue. Reusable equipment is not forecast or optimized; it is ordered by hand through purchase orders.
4. **Recommendations.** "Get recommendations" sends the forecast, stock, batches, supplier offers and other locations' stock to the optimizer and stores its PURCHASE or TRANSFER suggestions. A new run supersedes older PENDING suggestions for the same resource and location; suggestions a person modified are kept next to the newer one, and accepting either supersedes the other.
5. **Decision.** Accepting a PURCHASE creates a purchase order and an expected delivery, but stock changes only when the delivery is received. Accepting a TRANSFER changes nothing until the transfer is carried out.
6. **Alerts.** Rule alerts (low stock, expiring soon, delayed delivery) are re-evaluated after every change; "Re-check alerts now" re-evaluates them on demand for conditions caused only by time passing. ML alerts come from optimization runs. An alert and an open recommendation for the same resource at the same location are linked: the alert lists it as a "Suggested action" (with Accept), the recommendation lists the alert as "Related alert".
7. **Refresh all.** "Refresh all recommendations" (Recommendations tab) works in two passes over every active consumable resource at every location that has stock or movements. It first makes every forecast at one cutoff, then runs every optimization with those forecasts, so donors' forecasts are from the same day. One failing pair does not stop the rest. The same job runs automatically every day at `DAILY_REFRESH_TIME`; if the backend was not running at that time, it runs as soon as the backend starts that day (catch-up). Each run is recorded in `job_runs`; a database advisory lock and a unique row per day prevent overlapping or repeated runs, also with several backend processes.
8. **Needs attention.** The dashboard starts with open alerts and recommendations waiting for a decision, with their actions in place; the badge on "Alerts & Recommendations" counts open alerts plus undecided recommendations.
9. **Order requests.** A local user asks for a quantity of a resource for their location. Administrators are notified and see the request on the **Order requests** board (also counted on the dashboard). Approving picks a supplier with a current offer and creates the purchase order and expected delivery in one transaction. Rejecting requires a reason. The requester is notified either way.
10. **Notifications.** The bell next to the app name shows unread notifications: new alerts (to administrators and that location's users), new order requests, decisions on requests, and new recommendations from a refresh run (one per run).
11. **Several users at once.** Stock changes lock the rows they change. Edits carry a version, so a change made by someone else in the meantime gives a clear "reload and try again" (HTTP 409) instead of being overwritten. Approvals lock the request, so it can only be approved once.
12. **Planning policies** (admin page) set, per resource with location overrides, criticality, minimum required stock, coverage days and planning lead time. The planner uses them, and the simulated planner does too: it targets the larger of the minimum stock and its safety stock, plus the forecast demand over lead time + coverage. Saving or removing a policy recalculates the affected recommendations in the background.
13. **Expired stock write-off.** "Write off all expired…" on Inventory → Expiry (or "Write off" on one expired batch, or on an "expired" alert) first lists the expired batches and quantities, then sets their unreserved stock to 0 in one step. Each batch gets an adjustment noted "Expired write-off"; it is never recorded as consumption, so forecasts are not affected. Reserved quantity is kept and reported. Local users can do this for their own location only. Afterwards the expiry alerts resolve.
14. **Suppliers and offers** are entered by hand. Removing them is a soft delete: they leave lists, pickers and planning but stay in the history (a supplier can be restored; a removed offer is replaced by entering a new one).

Design choices and their reasons are in `docs/DECISIONS.md`.
