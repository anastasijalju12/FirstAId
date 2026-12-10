# Architecture

How FirstAId is built. The [README](../README.md) covers running it, and the [user guide](USER_GUIDE.md) covers using it. The reasons behind each choice are in [DECISIONS.md](DECISIONS.md).

## Components

```mermaid
flowchart LR
    browser[Browser] -->|"page, /api (same origin, session cookie)"| web[frontend: nginx + React]
    web -->|"/api/* proxied"| api[backend: FastAPI]
    api -->|SQLAlchemy, psycopg| db[(db: PostgreSQL 16)]
    api -->|"POST /ml/forecast, /ml/optimize (JSON, contract 2.0)"| ml[ml: ML service]
    subgraph bp [backend process]
        api
        sched[daily refresh loop]
    end
    sched --> db
    sched --> ml
```

| Component | Code | Role |
|---|---|---|
| `frontend` | `frontend/` | React 19 + TypeScript single-page app. In Docker, nginx serves it and forwards `/api/` to the backend. It looks up the `backend` address through Docker's DNS every 10 s, so a recreated backend container is found again. In development, the Vite dev server forwards `/api`. |
| `backend` | `backend/app` | FastAPI on port 8000. It is the only component that touches the database, and it runs the daily refresh as an asyncio task. On start, `docker-entrypoint.sh` runs `alembic upgrade head` and then `python -m app.bootstrap`, which seeds an empty database and/or creates the first admin. |
| `db` | `postgres:16` | All data. Constraints and indexes enforce the important rules (below). |
| `ml` | `ml-service/` | Person 2's forecasting model (Chronos-Bolt-Tiny), adaptive safety stock and decision engine, behind FastAPI on port 8001. It has one worker, the model is baked into the image, and it does no network access at runtime. It is stateless and changes nothing in FirstAId. |

The browser talks only to the backend's REST/JSON API under `/api/v1`. The backend talks to the ML service only through the `MLClient` interface.

## Backend layout

```
app/
  main.py            FastAPI app: routers, error handlers, /health, the daily refresh task in the lifespan
  bootstrap.py       first-run setup in the container (seed an empty DB, first admin)
  cli.py             create-admin, create-demo-users, list-users, fix-ml-alert-flags
  seed.py            the synthetic demo (210-day simulation through the services)
  core/              settings (config.py), database session, security (passwords, session token), errors, context
  api/auth.py        who is calling: session cookie, require_admin, location scoping for local users
  api/deps.py        shared helpers (re-evaluate rule alerts after a change, X-Total-Count)
  api/v1/            one router per area: auth, dashboard, inventory, resources, locations, suppliers, procurement,
                     deliveries, order-requests, planning, forecasts, recommendations, alerts, notifications, users
  services/          all business logic; routers only validate input, call a service and shape the answer
  models/            SQLAlchemy models (one file per area) and enums
  schemas/           Pydantic request/response models, including the ML contract (schemas/ml.py)
  integrations/      MLClient interface, HttpMLClient (the ML service), MockMLClient (fallback), SplitMLClient
alembic/             migrations (the schema is only changed through them)
tests/               pytest against a real PostgreSQL test database
```

Services do not depend on FastAPI. `inventory_service` is the only code that changes stock balances.

## Data model

There are 25 tables, plus Alembic's version table. Every table has an integer primary key.

| Area | Tables | Notes |
|---|---|---|
| Organization | `organizations`, `locations` | A location has a type (central warehouse, pharmacy, ward, storage, other); its name is unique per organization. |
| Catalog | `resources`, `medicines`, `medical_equipment` | A shared catalog plus one detail table per category (MEDICINE, MEDICAL_EQUIPMENT); a new category adds a table, not columns. Resources are deactivated, never deleted. |
| Stock | `batches`, `inventory_balances`, `stock_movements`, `consumption_records` | See [Stock ledger](#stock-ledger). |
| Suppliers | `suppliers`, `supplier_offers` | Offers carry the price, lead time, minimum order and availability. Both are soft-deleted (`is_active`), so history keeps them. |
| Procurement | `purchase_orders`, `purchase_order_items`, `expected_deliveries` | Each order item gets an expected delivery; a delivery can also be entered without an order. Stock changes only when a delivery is received, possibly in part. |
| Order requests | `purchase_requests` | A local user's request (SUBMITTED, APPROVED, REJECTED, CANCELLED). Approving links it to the purchase order it created. |
| Planning | `planning_policies` | Criticality, minimum required stock, coverage days and lead time (with its source). There is a resource default (`location_id` NULL, unique per resource) and optional per-location overrides (unique per resource and location). Values are checked by constraints (coverage and lead time 1–30 days). |
| Forecasts | `forecast_runs`, `forecasts` | `forecast_runs` keeps one ML forecast call whole (contract 2.0): the daily series, calibration, policy and cutoff. `forecasts` holds one row per horizon (7/14/30 days), by product or by ATC category, per location or for all of them. |
| Recommendations | `optimization_runs`, `recommendations` | One run per optimization call (plan-level warnings, risks, skipped donors, also for an empty plan); its PURCHASE / TRANSFER proposals with status and decision. |
| Alerts | `alerts` | Rule and ML alerts. At most one unresolved alert per `fingerprint` (partial unique index). |
| Users | `users`, `login_attempts` | Role ADMIN (no location) or LOCAL_USER (exactly one location); a check constraint enforces it. Emails are stored lowercase. `session_version` signs a user out everywhere when the password changes or the user is deactivated. |
| Notifications | `notifications` | One row per recipient, with `read_at`. |
| Jobs | `job_runs` | Each refresh run, with its trigger, status and summary. One SCHEDULED row per day (partial unique index). |

Every row that records something done by a person stores who did it: stock movements, decisions on recommendations, order requests, status changes of alerts. The acting user is taken from the session through a context variable, so services do not pass it around.

### Optimistic locking

`resources`, `suppliers`, `supplier_offers`, `planning_policies`, `recommendations`, `alerts`, `purchase_requests` and `users` have a `version` column; SQLAlchemy's `version_id_col` checks and bumps it on every update. Clients send the version they saw. If someone else changed the row in the meantime, the API answers **409** ("reload and try again") instead of overwriting.

Operations that must happen only once also lock their row (`SELECT … FOR UPDATE`): approving an order request, accepting a recommendation, receiving a delivery.

## Stock ledger

- **One balance row per location, resource and batch** (`inventory_balances`, unique with NULLs not distinct, so one row for equipment without batches). Check constraints: `quantity >= 0`, `reserved_quantity >= 0`, `reserved_quantity <= quantity`.
- **Every change is one transaction:**
  1. lock the affected balance rows;
  2. check the rule: no negative stock, never below the reserved quantity;
  3. update the balance and insert the signed `stock_movements` row.

  A balance never changes without its movement. `inventory_service.ledger_mismatches()` checks that every balance equals the sum of its movements (the seed and tests use it).
- **The history is append-only.** Movements are never updated or deleted; a mistake is corrected with an ADJUSTMENT.
  - Movement types are RECEIPT, CONSUMPTION, TRANSFER_IN, TRANSFER_OUT, ADJUSTMENT and RETURN.
  - A check constraint ties the sign to the type.
  - A receipt's document number is unique.
- **Medicines need batches** with a batch number (unique per resource) and an expiry date. Equipment is counted by quantity.
- **FEFO** (first expiry, first out): consumption and transfers take from the batch that expires first, unless a batch is chosen. The UI marks that batch "Use first".
- **Consumption** also writes a `consumption_records` row, the source of the history sent to the ML service. Transfers between locations are not consumption.
- **Expired write-off** sets the unreserved stock of expired batches to 0 as ADJUSTMENT movements noted "Expired write-off". It is never recorded as consumption, so forecasts are not distorted. Reserved stock is kept.
- **Reserved quantity** is part of the schema and respected by every check. No current operation reserves stock, so it is 0 in practice.

## Sign-in and roles

- **Session.** Sign-in sets a signed JWT in an httpOnly, `SameSite=Strict` cookie, valid for `SESSION_HOURS`. Every `/api/v1` route except `/auth/login` requires it. Passwords are hashed.
- **Throttling.** After `LOGIN_FREE_ATTEMPTS` failed attempts in a row for one email, each further attempt must wait (doubling, at most 15 minutes).
- **ADMIN:** everything, at every location.
- **LOCAL_USER:** one location. `scope_location` pins every location filter to the user's own location; asking for another one answers 404, exactly like a location that does not exist, so other locations are not revealed. A local user may:
  - see stock, history, alerts and deliveries of the location, and the catalog;
  - record consumption and adjustments, write off expired stock, receive deliveries;
  - acknowledge alerts;
  - send and cancel order requests.

  Admin-only: receipts without a delivery, transfers, prices and suppliers, forecasts, planning, recommendations, purchase orders, users.

## Alerts and recommendations

**Rule alerts** (source RULE) are derived data, re-evaluated after every change and on "Re-check alerts now":

- EXPIRING_SOON: a batch expires within `EXPIRY_WARNING_DAYS`, or has already expired (CRITICAL).
- SUPPLIER_DELAY: a delivery is DELAYED or past its expected date.
- LOW_STOCK: usable stock is below the safety stock of the latest recommendation that was not rejected or superseded.

A rule alert resolves itself when its condition no longer holds.

**ML alerts** (source ML, usually PREDICTED_SHORTAGE) come from optimization runs.

- They are upserted by fingerprint `ML:{type}:{resource}:{location}`, so a condition is never raised twice while unresolved.
- `is_simulated` follows the latest run that raised the alert.
- After a real run, the mock's ML alerts for that pair that the real run did not raise again are resolved.
- People acknowledge or resolve ML alerts.

**Recommendations:**

```
PENDING ──accept──► ACCEPTED ──(transfer done / delivery received)──► COMPLETED
   │  └──modify──► MODIFIED ──accept──► ACCEPTED
   ├──reject──► REJECTED            (a reason is required)
   └──newer run for the same resource + destination──► SUPERSEDED
```

- **A new successful run** for a resource at a destination supersedes the older PENDING proposals. MODIFIED ones carry a person's edit, so they stay next to the newer one. Accepting either supersedes the other.
- **Accepting a PURCHASE** creates a purchase order and an expected delivery in one transaction. The user picks the supplier from the current offers, because contract 2.0 proposes purchases without a supplier. The proposal becomes COMPLETED when the delivery is received.
- **Accepting a TRANSFER** changes nothing yet; it becomes COMPLETED when the transfer is recorded with that recommendation.
- **Rejecting or modifying one action of a plan** flags the plan's other undecided actions for review. Rejecting a TRANSFER also recomputes the pair without that donor.
- **Links.** An open alert and an open recommendation for the same resource and location are linked in the UI ("Suggested action" / "Related alert").

**Planning policy changes:** saving or removing a policy recalculates the affected pairs in the background. A resource default affects every planned location; an override affects its own location.

## Daily refresh

`refresh_service` makes forecasts and recommendations for every active consumable resource at every location that has stock or movements. Reusable equipment is skipped.

- **Two passes.** It first makes all forecasts at one cutoff, then runs all optimizations with those forecasts. So the donors' forecasts sent with a pair are from the same morning and are not computed twice.
  - One failing pair does not stop the rest; its stage (forecast or optimize) is reported.
  - A run where some pairs failed is PARTIAL.
- **Cutoff.** The planning cutoff is the last completed day (yesterday in `APP_TIMEZONE`), never a partial today. Stock is taken as at the end of that day.
- **When.**
  - Automatically at `DAILY_REFRESH_TIME` (SCHEDULED). The loop in `scheduler.py` checks every 5 minutes, so a backend that was down at 06:00 runs it as soon as it starts that day (catch-up).
  - On demand with "Refresh all recommendations" (MANUAL).
- **Guards.**
  - A PostgreSQL advisory lock prevents overlapping runs, also across several backend processes.
  - The unique SCHEDULED row per day prevents a second daily run.
  - A FAILED daily run is retried up to 3 times.
  - A daily run that the mock made does not count once the real ML is configured: it is run again.
- **Notifications.** One notification per run with new recommendations.

## Notifications

Notifications are written in the same transaction as the event, so both are stored or neither is.

| Event | Who is notified |
|---|---|
| New alert | Administrators and the users of the alert's location |
| New order request | Administrators |
| Request approved or rejected | The requester |
| A refresh created recommendations | Administrators (one per run) |

Except for new alerts, the person who caused an event is not notified of it. The bell in the header shows unread notifications; a notification links to its page.

## ML integration

- **Interface.** The backend uses `MLClient` (`integrations/ml_client.py`) with two calls, `forecast` and `optimize`. The JSON contract is in [ML_CONTRACT.md](ML_CONTRACT.md).
- **Default: contract 2.0 over HTTP** (`ML_CLIENT=http`, `ML_SCHEMA_VERSION=2.0`).
  - **Forecast request:** the history up to the cutoff (up to 365 days), stock and batches, open deliveries, and the effective planning policy.
  - **Forecast response:** the calibrated daily forecast with safety stock and reorder point. Without a complete policy it is a plain forecast with a warning and no plan.
  - **Optimize request:** the forecasts, the safety stocks, and the donor locations with their own forecasts.
  - **Optimize response:** a plan of PURCHASE and TRANSFER actions, risks without and with the plan, and alerts.
  - **Validation.** Every response is checked before anything is stored: request id, horizons, value ranges, referenced resources and locations. An invalid answer is rejected and nothing is saved.
- **Contract 1.0** is still supported (`ML_SCHEMA_VERSION=1.0`) for an older ML service: no policies or calibration.
- **Mock.** `MockMLClient` is used only when asked (`ML_CLIENT=mock`, or `-MockML` in Docker). `ML_OPTIMIZE_CLIENT=mock` keeps only the optimization simulated (`SplitMLClient`). In production the mock is refused unless `ALLOW_MOCK_ML_IN_PRODUCTION=true`.
- **`is_simulated`.** Every forecast, recommendation, optimization run and ML alert records whether a simulation produced it: the response's own flag, or the client's. The UI shows **SIMULATED** on those. Nothing made by the mock is ever relabelled as real; it is replaced by a real run instead.
- **Traceability.** Each stored result keeps the model name and version and the `request_id` of the call.
- **Another ML component.** It has to implement `POST /ml/forecast` and `POST /ml/optimize` as in [ML_CONTRACT.md](ML_CONTRACT.md) (the example payloads there are checked by the tests). Point `ML_SERVICE_URL` at it with `ML_CLIENT=http`; nothing else in the backend changes.
