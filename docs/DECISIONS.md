# Design decisions

Decisions agreed with the project owner (marked **agreed**) and technical choices made during
implementation where the spec left room (marked **implementation**). Spec: [SPEC.md](SPEC.md).

## Scope and conventions

- **agreed** Everything in English (UI, code, API, docs). No login/auth.
- **agreed** Repo layout: `backend/` (FastAPI), `frontend/` (React + TS + Vite), `docker-compose.yml`, `docs/`.
- **implementation** Quantities are integers in the resource's `unit` (packages, vials, pieces...). Money is
  `NUMERIC(12,2)` in the DB and a JSON number in the API; currency comes from the `CURRENCY` setting (default RSD).
- **implementation** List endpoints return a plain JSON array; the total row count is in the `X-Total-Count`
  header (`limit`/`offset` query parameters).
- **implementation** Enums are stored as `VARCHAR` + `CHECK` constraint (not PostgreSQL enum types), so a new
  value is a one-line migration.
- **implementation** SQLAlchemy 2.1 is used (2.0-style API). DB access is synchronous; the ML client interface is
  async, as the spec requires. Endpoints that call the ML component are `async` and do short synchronous DB work.

## Resources

- **agreed** Shared `resources` catalog + `medicines` / `medical_equipment` detail tables. Adding a category =
  one enum value + one detail table + one entry in `BATCH_TRACKED_CATEGORIES` if it uses batches.
- **agreed** A `medical_equipment` row is a model-level catalog item tracked by quantity without batches;
  individual serial-numbered devices are a later extension.
- **implementation** `DELETE /resources/{id}` only sets `is_active=false`. Inactive resources cannot be received,
  ordered or offered, but existing stock can still be consumed or moved.
- **implementation** The forecasting "category code" of a medicine is its ATC code. Category-level forecasts
  aggregate all medicines whose ATC code starts with the requested prefix (all must share the same unit).

## Inventory ledger

- **implementation** `stock_movements.quantity` is a **signed delta** (+ in, − out). For every
  (location, resource, batch), `inventory_balances.quantity` = sum of its movements. A CHECK enforces the sign per
  type (RECEIPT/TRANSFER_IN > 0, CONSUMPTION/TRANSFER_OUT < 0, ADJUSTMENT/RETURN either way, never 0).
- **implementation** Extra movement columns: `operation_id` (groups all rows written by one operation, e.g. both
  sides of a transfer or a FEFO split), `reference_type` + `reference_id` (e.g. `DELIVERY` + id,
  `RECOMMENDATION` + id), `document_number` (supplier delivery-note number of a direct receipt; unique, which
  blocks recording the same delivery note twice).
- **implementation** Only `inventory_service` writes balances. Each operation locks the balance rows
  (`SELECT ... FOR UPDATE`), checks the rule, updates the balance and inserts the movement in one transaction.
  A test proves that without the lock a concurrent consumption would oversell.
- **implementation** Defence in depth in the database: `CHECK (quantity >= 0)`, `CHECK (reserved_quantity >= 0)`,
  `CHECK (reserved_quantity <= quantity)`; triggers reject `UPDATE`/`DELETE` on `stock_movements` and
  `consumption_records` (history is append-only; corrections are new ADJUSTMENT movements).
- **agreed** Unique balance per (location, resource, batch) including NULL batch: `UNIQUE NULLS NOT DISTINCT`
  (PostgreSQL 15+).
- **agreed** Consumption without a batch uses FEFO and may split across batches. **implementation** FEFO and
  transfers skip expired batches; consuming/transferring an explicitly chosen expired batch is refused (409).
  Expired stock leaves only through an ADJUSTMENT (with a reason).
- **implementation** A batch is identified by (resource, batch_number). Receiving an existing batch number with a
  different expiry date is refused (409). `batches.unit_cost` is set on first receipt and not overwritten.
- **implementation** Each CONSUMPTION movement gets one `consumption_records` row (linked by
  `stock_movement_id`). Transfers and adjustments never create consumption records.
- **implementation** `reserved_quantity` exists and is respected (only `quantity − reserved` can be consumed or
  moved), but there is no reservation API yet (not in the spec).
- **implementation** Transfers are allowed only between locations of the same organization.

## Procurement

- **agreed** `purchase_orders` (supplier, status DRAFT/ORDERED/PARTIALLY_RECEIVED/RECEIVED/CANCELLED,
  recommendation_id, note, timestamps) and `purchase_order_items` (resource, destination location, quantity,
  unit price). `expected_deliveries` has `purchase_order_item_id` (nullable) and `destination_location_id`.
- **implementation** `POST /procurement` creates the order as ORDERED with one expected delivery per item.
  DRAFT exists in the enum for later use. The PO status is derived from its deliveries (all received → RECEIVED,
  some → PARTIALLY_RECEIVED, all cancelled → CANCELLED).
- **agreed** Delivery receipt payload: `batch_number` + `expiry_date` (required for medicines), optional
  `unit_cost` (stored on the batch; defaults to the PO item price). **implementation** optional
  `received_quantity` (defaults to the expected quantity) is stored on the delivery. One delivery = one batch.
- **agreed** Duplicate receipt is prevented by locking the delivery row and checking its status.
- **implementation** Delivery status changes via PATCH: PENDING/IN_TRANSIT/DELAYED can move between each other
  or to CANCELLED; RECEIVED is set only by `/receive`; RECEIVED and CANCELLED are final.
- **implementation** Several offers per (supplier, resource) may exist over time; the latest `last_updated_at`
  is the current offer. `GET /supplier-offers` returns only current offers unless `current_only=false`.
- **agreed** Inventory value = quantity × batch `unit_cost`, falling back to the latest supplier offer price.

## ML integration

- **agreed** Model-agnostic contract with `schema_version` and `frequency` (DAILY/WEEKLY); forecast output is a
  list of `{horizon_days, predicted_quantity, lower_bound, upper_bound}`; expected deliveries are a list with
  dates and quantities; the optimization request includes batches with expiry dates; optional `metadata`.
  Full contract: [ML_CONTRACT.md](ML_CONTRACT.md).
- **agreed** `MLClient` interface with `MockMLClient` and `HttpMLClient` (`ML_SERVICE_URL`), selected by
  `ML_CLIENT`. `ML_CLIENT=mock` is refused at startup when `APP_ENV=production` (unless explicitly allowed).
- **agreed** Forecasts and recommendations store `is_simulated`, model name/version and `request_id`.
- **implementation** History sent to the ML component starts on the first day the resource was tracked (first
  stock movement) or `history_days` ago, whichever is later. Inside that window a day without consumption is a
  real 0; before it there is no data, so nothing is sent (missing ≠ zero). The last point is today (may be partial).
- **implementation** Any invalid ML response (wrong request_id, horizons, unknown location/supplier...) is rejected
  as a whole with HTTP 502 and nothing is stored.
- **implementation** Optimization endpoint: `POST /recommendations/generate` (resource + location). It uses the
  latest stored forecast, generating one first if none exists.

## Alerts and recommendations

- **agreed** `alerts.status`: OPEN, ACKNOWLEDGED, RESOLVED. Rule-based alerts from the backend
  (EXPIRING_SOON, SUPPLIER_DELAY, low stock vs safety stock); PREDICTED_SHORTAGE / DEMAND_SPIKE / EXCESS_STOCK
  (and INSUFFICIENT_CAPACITY) can come from ML output.
- **implementation** New alert type `LOW_STOCK`: usable stock below the safety stock of the latest non-rejected
  recommendation for that resource/location.
- **implementation** Each alert has a `fingerprint` of its condition; at most one unresolved alert per fingerprint
  (partial unique index). Rule evaluation runs after every stock/delivery/recommendation change and on demand
  (`POST /alerts/evaluate`); RULE alerts whose condition disappeared are auto-resolved.
- **agreed** Accepting PURCHASE creates a purchase order + expected delivery; stock changes only on receipt.
  **implementation** When that PO is fully received the recommendation becomes COMPLETED.
- **agreed** Accepting TRANSFER only sets ACCEPTED; `POST /inventory/transfers` with `recommendation_id` moves the
  stock and sets COMPLETED.
- **implementation** PATCH on a recommendation (PENDING/MODIFIED only) sets MODIFIED and keeps the ML's original
  values in `original_values`. Accept/modify validate: resource active, supplier active and has a current offer,
  quantity ≥ minimum order quantity and ≤ supplier's stated available quantity, locations exist, belong to the same
  organization and differ; accepting a TRANSFER also checks that the source has enough usable stock.
- **agreed** Recommendation status `SUPERSEDED` (added by migration `a7b7d01c226a`). When an optimization run for a
  resource + destination location succeeds, that pair's older PENDING (since round 2: not MODIFIED, see below) recommendations become
  SUPERSEDED in the same transaction (ACCEPTED/COMPLETED/REJECTED are kept). **implementation** This also happens
  when the new run proposes nothing: its "nothing needed" answer replaces the stale proposals. SUPERSEDED cannot
  be accepted, modified or rejected (409); list views and the dashboard hide it unless `status=SUPERSEDED` is asked.

## Seed data

- **agreed** Synthetic only, labelled as such. **implementation** Opening state: empty database on day
  today − 120. A day-by-day simulation then calls the real services (receipts, POs, delivery receipts, transfers,
  consumption) with back-dated timestamps, so balances equal the sum of movements by construction; the seed
  verifies this at the end.

## Environment

- **implementation** Docker cannot run on the development machine yet (CPU virtualization disabled in BIOS), so
  PostgreSQL 16 is installed locally and `docker-compose.yml` is untested until that is fixed.

## Testing

- **implementation** The section 13 acceptance scenario is an automated API test (`tests/test_acceptance.py`) for a
  medicine (modify, then accept) and for equipment (reject, regenerate, then accept). It uses the real mock ML client,
  wrapped to record what the backend sends. The organization is the only data created directly in the database,
  because the spec has no API for organizations (they are seed master data); everything else goes through HTTP.
- **implementation** Frontend–backend integration is checked by `tests/test_frontend_contract.py`: every `api.*` call
  in `frontend/src` must match a route and method in the backend's OpenAPI schema. The full scenario was also walked
  through by hand in the browser (see the Phase 7 and 8 reports).

## Round 2 (user feedback, part 1)

- **implementation** Totals per resource: `GET /inventory/summary` aggregates in SQL (one grouped query per resource,
  one per resource+location). Active resources with no stock are listed with zeros, so "how much do we have" also
  shows what is missing. `usable_available` excludes expired batches; `nearest_expiry` ignores expired batches.
  The Inventory page opens on "Totals by resource"; a row expands to per-location subtotals and links to the batch view.
- **implementation** FEFO reminder: the backend sets `use_first` on a balance row when it is the batch automatic
  consumption would take next at that location (same order as allocation: earliest expiry, expired excluded), and
  only when the location holds two or more usable batches (a single batch needs no hint). The batch view shows a
  "Use first" badge with a legend; consumption and transfer forms show a non-blocking warning when a later-expiring
  batch is chosen by hand. Adjustments get no warning (they correct a specific batch on purpose).
- **implementation** Resources: `POST /resources/{id}/activate` undoes a deactivation (`DELETE` stays the soft
  deactivate); the list shows Activate on inactive rows.
- **implementation** Alerts: ACKNOWLEDGED -> OPEN is allowed ("Unacknowledge"); RESOLVED stays final.
- **implementation** The Suppliers and offers tab states that suppliers and offers are entered by hand and not
  fetched from external sources.
- **implementation** Removing suppliers and offers is a soft delete, because batches, purchase orders, deliveries
  and offers in the history refer to them. `DELETE /suppliers/{id}` sets `is_active=false` (refused with 409 while the
  supplier has open purchase orders or deliveries); removed suppliers are hidden from `GET /suppliers` and pickers
  unless `include_removed=true`, cannot get offers or orders, and `POST /suppliers/{id}/restore` brings them back.
  `DELETE /supplier-offers/{id}` sets `withdrawn_at` (migration f6f8f8e75f7f): the offer is kept in history but is no
  longer current, so recommendations, the optimizer input and order defaults ignore it. Withdrawing the latest offer
  leaves the pair with no current offer (an older offer does not come back); entering a new offer restores it.
- **implementation** Alerts and recommendations are linked at read time by (resource, location), not by a stored
  foreign key. `AlertRead.suggested_actions` lists open recommendations (PENDING, MODIFIED, ACCEPTED) whose destination
  is the alert's location; `RecommendationRead.related_alerts` lists unresolved alerts for the same pair. This links
  rule alerts (e.g. LOW_STOCK raised after the run) as well as ML alerts from the same run, and links disappear on
  their own when the alert is resolved or the proposal decided or superseded. Each list is linked with one bulk query.
- **UI** "Re-check rules" is now "Re-check alerts now" with a tooltip; the Alerts page has a collapsible "How alerts
  and recommendations work" panel; `/alerts?tab=…&id=N` shows a single alert or recommendation (used by the links).
- **UI** The dashboard opens with "Needs attention": unresolved alerts (OPEN before ACKNOWLEDGED, then by severity,
  newest first; up to 20) with Acknowledge / Resolve and the linked suggested actions, and recommendations waiting
  for a decision (PENDING / MODIFIED; up to 20) with Accept / Modify / Reject in the same dialogs as the Alerts page.
  The navigation item "Alerts & Recommendations" shows a badge = OPEN alerts + recommendations waiting for a decision
  (red when an open alert is critical or high, amber otherwise), from `GET /dashboard/attention`; it refreshes on
  navigation, after each action and every 60 s. Acknowledging an alert takes it off the badge but keeps it listed
  until resolved — "acknowledged" means "someone is on it".

## Round 2 (part A: refresh all + daily run)

- **implementation** `POST /recommendations/refresh-all` runs `recommendation_service.optimize` (with a fresh
  forecast) for every active resource × location that has inventory rows or stock movements — the same code path as
  "Get recommendations", so the supersede rule applies. Each pair has its own session and transaction; a failing
  pair is rolled back, logged and listed in the summary (status PARTIAL), and the run continues. Rule alerts are
  re-evaluated once at the end. The work runs in a worker thread so the API stays responsive.
- **implementation** The daily run is an asyncio task started in the FastAPI lifespan (no Celery). It checks every
  5 minutes (or exactly at the due time): "is it past DAILY_REFRESH_TIME (APP_TIMEZONE) and has today's scheduled run
  not completed?" — the same check gives the catch-up after a missed morning. Guards: a PostgreSQL advisory lock held
  for the whole run (manual and scheduled runs share it, a manual click during a run gets 409), and a partial unique
  index on `job_runs (job_name, run_date) WHERE trigger = 'SCHEDULED'`. A FAILED daily run (the job itself failed,
  e.g. database down) is retried on the next checks, at most 3 attempts per day; a RUNNING row left by a crashed
  process is treated as failed, because nobody holds the lock. Tests switch the loop off (DAILY_REFRESH_ENABLED=false)
  and drive the job directly.
- **decision (coordinator, on my question)** A new run (single, refresh-all or daily) supersedes only PENDING
  proposals for that resource + destination. MODIFIED ones carry a person's edit and survive; the API lists the
  undecided proposals of other runs for the same pair as `alternatives` (UI: "Newer proposal: #N" / "Edited earlier
  proposal: #M"). Accepting one supersedes the undecided proposals of OTHER runs for that pair in the same transaction;
  proposals of the same run (e.g. a transfer plus a purchase for the rest) complement each other and stay.

## Round 2 (part B: users, sign-in, local users, order requests, notifications, concurrent use)

- **decision (user)** Two roles. ADMIN sees and does everything as before. LOCAL_USER works at exactly one location
  and must not do transfers or see stock at other locations: "deeper insight" (org totals, stock value, forecasts,
  recommendations, suppliers, offers, prices, purchase orders, users, refresh-all, catalog edits) is admin-only.
- **implementation** `users` table: email unique and stored lowercase (CHECK), Argon2 hash (pwdlib), role, location
  (required exactly for LOCAL_USER, CHECK), is_active, session_version, last_login_at, version. No self-registration:
  the first admin comes from `python -m app.cli create-admin` (password prompted, never stored in code); demo users
  only when `SEED_DEMO_*_PASSWORD` are set in `.env`. An admin cannot deactivate or demote themselves, and the last
  active admin cannot be removed (checked under a lock on the admin rows).
- **implementation** Session = signed JWT (HS256, `JWT_SECRET`) in an httpOnly, SameSite=Strict cookie, 8 h. The
  token carries the user's `session_version`; a password reset, deactivation or role/location change bumps it, so
  older cookies stop working immediately. Failed logins are counted per email in the database (also for unknown
  emails, with a dummy hash check so timing does not reveal which emails exist); after 5 failures each further
  attempt waits 2^n s (max 15 min, HTTP 429 + Retry-After). Every endpoint except `/health`, `/auth/login` and
  `/auth/logout` requires a session; a test enumerates all routes from the OpenAPI document to prove it.
- **implementation** Who did what: the acting user is put in a context variable by the auth dependency; stock
  movements and purchase orders take it as a column default, and services set it on recommendation decisions, alert
  status changes and delivery receipts. The API returns the names (`created_by_name`, ...).
- **implementation** Local-user scope is enforced in the backend, per router: list endpoints are forced to the
  user's location; a request for another location's data answers 404 exactly as for a missing one (no hint that it
  exists); admin-only actions answer 403. Prices (`unit_cost`) are blanked for local users, and a unit cost they send
  on a delivery receipt is ignored. A local user may record consumption and adjustments at their location, receive
  deliveries addressed to it, acknowledge/unacknowledge (not resolve) its alerts and create/cancel order requests.
  Their dashboard is `GET /dashboard/location` (stock counts, alerts, deliveries, expiring batches, recent changes;
  no values or recommendations). An authorization-matrix test sends every admin-only route as a local user.
- **implementation** Order requests (`purchase_requests`): SUBMITTED → APPROVED | REJECTED | CANCELLED. A local user
  sees the requests of their location (not only their own, so colleagues do not send duplicates); only the requester
  can cancel, and only while SUBMITTED. Approval (admin) requires a supplier with a current offer, may change the
  quantity and expected date, and creates the purchase order and expected delivery to the requesting location in the
  same transaction as the status change; as with accepting a recommendation, it means the order was actually placed.
  Rejection needs a reason. The request row is locked (`SELECT ... FOR UPDATE`) and status + version are checked
  under the lock, so two admins approving at once produce exactly one order (tested with two concurrent threads).
- **implementation** Notifications are rows per recipient, written in the same transaction as the event: a new alert
  → admins + users of that location (this also covers delayed deliveries, which raise SUPPLIER_DELAY); a new order
  request → admins; approved/rejected → the requester; a refresh-all run (manual or daily) that created
  recommendations → admins, one per run. The person who caused an event is not notified about it. The UI polls the
  unread count every 30 s (no websockets: enough for this scale and works behind any proxy).
- **implementation** Optimistic locking: `version` (SQLAlchemy `version_id_col`) on resources, suppliers, supplier
  offers, recommendations, alerts, users and order requests. Read responses include it; update requests may send it
  and a different value gives 409 "changed by someone else". Independently of what the client sends, the version
  column makes the database UPDATE conditional, so two transactions can never silently overwrite each other (the
  loser gets 409). The frontend always sends the version it displayed.
- **note** Concurrent use over a network: all stock changes already lock the affected balance rows and write the
  balance and the movement in one transaction (tested with parallel updates), the daily job is guarded by an advisory
  lock, and the points above cover edits and approvals. Several people can therefore work against one PostgreSQL
  server at the same time. For use outside a trusted network, put the app behind HTTPS and set `COOKIE_SECURE=true`.
- **decision (user)** "Needs attention" is collapsed by default at the top of both dashboards: one line with the
  counts, coloured by the most severe open alert; the open/closed choice is remembered per user in the browser.
  Local users get no location filters or pickers (their location is shown as a fixed label).
- **implementation** Order request from an alert (local users, on alerts about a resource at their location, except
  EXCESS_STOCK): `GET /order-requests/template?alert_id=` prefills resource, note "From alert #N: …" and a quantity
  taken from the newest undecided recommendation for that resource there (with its order-by date), else safety stock
  minus usable stock, else empty. It exposes no prices or suppliers. The request stores `alert_id` (the admin board
  links back to the alert). If a request for that resource at that location is already waiting, the alert shows
  "Request #N waiting for approval" instead of the button (`open_request_id` on alerts).
- **implementation** Cancelling a request notifies the admins ("Request #N cancelled by …") and marks their original
  "new request" notification read, in the same transaction; a link to a request opens it whatever its status.

## Docker

- **implementation** One command: `start.ps1` (or `docker compose up -d --build`). Three services: `db`
  (postgres:16, named volume, healthcheck, no published port, so a local PostgreSQL on 5432 is untouched), `backend`
  (python:3.12-slim, non-root user, healthcheck on /health, not published) and `frontend` (multi-stage: Vite build,
  then nginx serving the SPA and proxying `/api` to the backend). The browser sees one origin (port 8080), so the
  httpOnly SameSite=Strict cookie needs no CORS. Startup order follows the healthchecks: db, backend, frontend.
- **implementation** The backend entrypoint runs `alembic upgrade head`, then `app.bootstrap`, then uvicorn with
  proxy headers. `app.bootstrap` loads demo data only when SEED_DEMO=true AND the database is empty. It creates a first
  admin only when FIRST_ADMIN_EMAIL/PASSWORD are set AND no active admin exists. Both are idempotent, so a restart
  never re-seeds.
- **decision** In containers APP_ENV defaults to `production` (JWT_SECRET mandatory, enforced by compose and by the
  settings check). ALLOW_MOCK_ML_IN_PRODUCTION defaults to true until a real ML service is connected; mock results
  stay marked SIMULATED. Secrets live only in the git-ignored root `.env`. `start.ps1` generates missing ones with a
  cryptographic RNG and never prints them. It reuses the local demo passwords from `backend/.env`, so the same demo
  sign-ins work in both setups.
- **tested** Fresh volume: all 10 migrations, seed (ledger check passed), 3 demo users, and the daily-run catch-up
  (26 pairs, 21 recommendations). Sign-in as admin and as a local user via port 8080, with local-user scope
  (403 on suppliers). `docker compose down` + `up`: data kept, no re-seed, the daily run not repeated.
