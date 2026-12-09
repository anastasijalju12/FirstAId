# FirstAId

Inventory and early procurement planning for medicines and medical equipment. It records stock by location and batch, keeps a full movement history, forecasts consumption through a pluggable ML component and turns forecasts into purchase or transfer recommendations that a person accepts, modifies or rejects.

> All demo data is synthetic. Forecasts and recommendations from the built-in mock ML component are marked **SIMULATED**; they are arithmetic, not predictions.

## Contents

```
backend/    FastAPI + SQLAlchemy 2 + Alembic (Python 3.12)
frontend/   React 19 + TypeScript + Vite + Tailwind + Recharts
docs/       SPEC.md (requirements), DECISIONS.md (design decisions), ML_CONTRACT.md (backend <-> ML JSON contract)
docker-compose.yml   PostgreSQL + backend + frontend (not yet tested, see below)
```

## Run locally (tested on Windows 10)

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
copy .env.example .env      # then set the password in DATABASE_URL and TEST_DATABASE_URL
.venv\Scripts\python -m alembic upgrade head
.venv\Scripts\python -m app.seed --reset      # synthetic demo data (120 days of history)
.venv\Scripts\python -m uvicorn app.main:app --port 8000
```

The API is at http://localhost:8000/api/v1. Interactive docs are at http://localhost:8000/docs, and the health check is at `/health`.

`python -m app.seed --reset` empties all tables and rebuilds the demo data through the same services the API uses. Run it any time you want a clean demo.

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
- a check that every API call in the frontend matches a backend route (`tests/test_frontend_contract.py`).

## Configuration

All settings come from environment variables or `backend/.env`; see `backend/.env.example`. Never commit `.env` files.

| Variable | Meaning |
|---|---|
| `DATABASE_URL` | PostgreSQL connection (`postgresql+psycopg://...`) |
| `TEST_DATABASE_URL` | Database used and wiped by pytest; its name must contain `test` |
| `APP_ENV` | `development`, `test` or `production` |
| `ML_CLIENT` | `mock` (simulated results) or `http` (real ML service) |
| `ML_SERVICE_URL`, `ML_TIMEOUT_SECONDS` | Address and timeout of the ML service when `ML_CLIENT=http` |
| `EXPIRY_WARNING_DAYS` | How early "expiring soon" alerts are raised (default 30) |
| `CURRENCY` | Currency label for stock value (default RSD) |
| `DAILY_REFRESH_ENABLED` | Run "refresh all recommendations" automatically every day (default true) |
| `DAILY_REFRESH_TIME` | Local time of the daily run, HH:MM (default 06:00) |
| `APP_TIMEZONE` | Time zone for the daily run (default Europe/Belgrade) |
| `CORS_ORIGINS` | Allowed frontend origins |

In `production` the mock is refused unless `ALLOW_MOCK_ML_IN_PRODUCTION=true`.

## Connecting a real ML component

The backend talks to ML only through `MLClient` (`backend/app/integrations/ml_client.py`). The real service has to implement two JSON endpoints, `POST {ML_SERVICE_URL}/ml/forecast` and `POST {ML_SERVICE_URL}/ml/optimize`, as described in `docs/ML_CONTRACT.md`, with example payloads that the tests validate. Then set `ML_CLIENT=http` and `ML_SERVICE_URL`. Nothing else changes: results are stored with the model name and version, `request_id` and `is_simulated=false`.

## How the main flow works

1. **Receipt.** A receipt creates the batch (medicines need a batch number and expiry date; equipment is counted by quantity) and increases the balance. It also writes a stock movement in the same transaction.
2. **Consumption.** Consumption takes from the batch that expires first (or from a chosen batch). Stock can never go negative.
3. **Forecast.** Generating a forecast sends the consumption history to the ML component and stores the 7/14/30-day results.
4. **Recommendations.** "Get recommendations" sends the forecast, stock, batches, supplier offers and other locations' stock to the optimizer and stores its PURCHASE or TRANSFER suggestions. A new run supersedes older PENDING suggestions for the same resource and location; suggestions a person modified are kept next to the newer one, and accepting either supersedes the other.
5. **Decision.** Accepting a PURCHASE creates a purchase order and an expected delivery, but stock changes only when the delivery is received. Accepting a TRANSFER changes nothing until the transfer is carried out.
6. **Alerts.** Rule alerts (low stock, expiring soon, delayed delivery) are re-evaluated after every change; "Re-check alerts now" re-evaluates them on demand for conditions caused only by time passing. ML alerts come from optimization runs. An alert and an open recommendation for the same resource at the same location are linked: the alert lists it as a "Suggested action" (with Accept), the recommendation lists the alert as "Related alert".
7. **Refresh all.** "Refresh all recommendations" (Recommendations tab) runs forecast + optimization for every active resource at every location that has stock or movements; one failing pair does not stop the rest. The same job runs automatically every day at `DAILY_REFRESH_TIME`; if the backend was not running at that time, it runs as soon as the backend starts that day (catch-up). Each run is recorded in `job_runs`; a database advisory lock and a unique row per day prevent overlapping or repeated runs, also with several backend processes.
8. **Needs attention.** The dashboard starts with open alerts and recommendations waiting for a decision, with their actions in place; the badge on "Alerts & Recommendations" counts open alerts plus undecided recommendations.
9. **Suppliers and offers** are entered by hand. Removing them is a soft delete: they leave lists, pickers and planning but stay in the history (a supplier can be restored; a removed offer is replaced by entering a new one).

Design choices and their reasons are in `docs/DECISIONS.md`.

## Docker (not yet tested)

`docker-compose.yml` and the Dockerfiles are written but have **not been run**: Docker needs CPU virtualization, which is currently disabled in the BIOS of the development machine. Intended use:

```powershell
copy .env.example .env      # set POSTGRES_PASSWORD
docker compose up --build
docker compose exec backend python -m app.seed --reset
```

When it works, the frontend will be at http://localhost:8080 and the API at http://localhost:8000. PostgreSQL is published on port 5433 so it does not clash with a local installation.
