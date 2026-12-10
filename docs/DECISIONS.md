# Design decisions

Decisions agreed with the project owner (marked **agreed**) and technical choices made during
implementation where the spec left room (marked **implementation**). Spec: [SPEC.md](SPEC.md).

## Scope and conventions

- **agreed** Everything in English (UI, code, API, docs). No login/auth. *(Superseded in round 2: sign-in with
  ADMIN and LOCAL_USER roles, see "Round 2 (part B)".)*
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
  *(Superseded on 10.12.2026: history ends on the planning cutoff, yesterday; see "ML integration 2.0".)*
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
  today − 210 (120 before 10.12.2026). A day-by-day simulation then calls the real services (receipts, POs, delivery receipts, transfers,
  consumption) with back-dated timestamps, so balances equal the sum of movements by construction; the seed
  verifies this at the end.

## Environment

- **implementation** Docker cannot run on the development machine yet (CPU virtualization disabled in BIOS), so
  PostgreSQL 16 is installed locally and `docker-compose.yml` is untested until that is fixed. *(Superseded: Docker
  runs now, see "Docker".)*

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
  stay marked SIMULATED. *(Superseded: the default is now false; only `docker-compose.mock.yml` sets it, see "Mock
  fallback" under ML integration 2.0.)* Secrets live only in the git-ignored root `.env`. `start.ps1` generates missing ones with a
  cryptographic RNG and never prints them. It reuses the local demo passwords from `backend/.env`, so the same demo
  sign-ins work in both setups.
- **tested** Fresh volume: all 10 migrations, seed (ledger check passed), 3 demo users, and the daily-run catch-up
  (26 pairs, 21 recommendations). Sign-in as admin and as a local user via port 8080, with local-user scope
  (403 on suppliers). `docker compose down` + `up`: data kept, no re-seed, the daily run not repeated.

## ML integration 2.0 (10.12.2026, with person 2's answers)

- **agreed** Contract 2.0 next to 1.0, switched by `ML_SCHEMA_VERSION` (default 1.0) so nothing changes until both
  sides support it; 2.0-only fields are not sent in a 1.0 request; a response must echo the request's version.
  Details and examples: [ML_CONTRACT.md](ML_CONTRACT.md#contract-20-agreed-with-person-2-10122026).
- **agreed** Planning cutoff = the last completed day (yesterday in `APP_TIMEZONE`); `forecast_date = cutoff + 1`.
  **implementation** Stock "at the cutoff" = the current balance plus consumption recorded for dates after the
  cutoff (added back, because day 0 of the forecast covers it); other movements since the cutoff (receipts,
  transfers) count as they are. This is the "clearly defined refresh" the ML side allowed instead of a historical
  snapshot. Open deliveries due on or before the cutoff are sent with `overdue: true`.
- **agreed** Expiry date = last usable day (the backend's existing convention). The V2 draft of person 2 still says
  "first unusable day"; their draft, simulator/Digital Twin comparisons and FEFO tests need to change to match.
- **agreed** Planning policy per resource and location (criticality, minimum required stock, coverage days, lead
  time with its source), inheriting each value from the resource's default. **implementation** Table
  `planning_policies` with partial unique indexes (one default per resource, one override per location), optimistic
  locking, admin page "Planning policies" with the effective values and what is missing. No silent defaults: an
  incomplete policy sends `planning_policy: null` (forecast only). `tracks_expiry` follows the resource
  (`requires_batches`). The shortest supplier offer may fill the lead time only as a labelled
  `SUPPLIER_OFFER_ESTIMATE` (button on the page, warning shown).
- **agreed** Reusable medical equipment is not sent to the ML planner (forecast and optimize answer 422; the
  refresh skips it); it is ordered manually through purchase orders.
- **implementation** `forecast_runs` keeps each forecast call whole (daily and raw series, calibration, the policy
  and lead time sent, warnings, model, cutoff); `forecasts` keeps the horizon totals and points to it. Existing
  forecasts were linked to backfilled 1.0 runs by the migration. A 2.0 response is rejected (502, nothing stored)
  when its daily series does not add up to the horizon totals, is too short, or its calibration is for another
  policy than the one sent.
- **agreed** PURCHASE proposals carry no supplier in 2.0. **implementation** Accepting one requires `supplier_id`;
  `GET /recommendations/{id}/supplier-options` lists current offers (cost, lead time, MOQ fit) and the accept dialog
  warns when the chosen supplier's lead time is longer than the planning lead time the plan assumed. The quantity
  of such a proposal can still be modified before a supplier is chosen.
- **agreed** Transfers name their batches (`expected_impact.batches`), validated against the donor's batches and
  quantities; the source must be one of the donors sent.
- **agreed** Plan quantities assume the whole plan is carried out. **implementation** Rejecting or changing one
  action sets `plan_warning` on the plan's other undecided actions. Rejecting a TRANSFER also re-optimizes the pair
  in the background without that donor (otherwise the same transfer would be proposed again), unless an accepted
  transfer for the pair is still waiting to be carried out (its stock is not visible to the optimizer yet).
  Rejecting a PURCHASE does not recompute (it would propose the same purchase again); the transfer stays valid on
  its own and is only flagged.
- **implementation** `optimization_runs` stores each optimization's plan-level metadata (risks, warnings, skipped
  donors), also for an empty plan; the recommendations list shows them. `PREDICTED_SHORTAGE` alerts from the ML side
  go through the existing deduplication.
- **implementation** The morning refresh runs in two passes: all forecasts at one cutoff, then all optimizations
  reusing them (no second model call; a pair whose forecast failed is not optimized and its location is sent as a
  donor without a forecast). Failures report their stage.
- **implementation** Seed: 210 days of history (≥ 180 completed days per pair for calibration) and synthetic
  policies (`is_synthetic`), one pair group deliberately without a lead time to show the incomplete case.
  *(Superseded by the new demo seed: every pair has a complete policy, one clear example per feature; see README.)*
- **decision** Docker phase 0: person 2's service (forecast 1.0 only today) runs as the `ml` container; the backend
  uses it for forecasts and the marked mock for optimization (`ML_OPTIMIZE_CLIENT=mock`, `SplitMLClient`).
  Their code is copied in unchanged at a pinned commit; `ml/serve.py` (ours) loads the model at startup from the
  weights baked into the image and adds `/ready` for the healthcheck. One worker (each would hold a model copy).
  *(Superseded: contract 2.0 for both calls is the default, and the code lives in `ml-service/`; see the entries
  below.)*
- **decision** The ML image builds **offline** from inputs that `ml/vendor.py` fetches and verifies on the host
  (hash-pinned wheels resolved for Linux with uv, the model file checked against the Hub's SHA-256 for the pinned
  revision, the code at the pinned commit). Reason: reproducible, verifiable builds, and on the development machine
  the antivirus intercepts HTTPS from containers (containers do not trust its certificate), so pip/git inside a
  build fail. We did not add the antivirus root certificate to the image. *(Superseded: the default build now
  downloads the pinned, hash-checked inputs; `ml-service/docker/vendor.py` is the offline opt-in.)*
- **tested** (phase 0, historical) `docker build --network=none` of the ML image; `start.ps1 -WithML`; container ready in 14 s (model load
  0.15 s); forecast cold 1.1 s, warm 14–23 ms (90/180/210 days); full refresh of the demo data (18 pairs) 1.8–2.6 s
  with real forecasts stored as not simulated and mock recommendations marked SIMULATED. `ML_TIMEOUT_SECONDS` stays
  30 (to be re-measured for 2.0 calibration, ~31 model calls per forecast).
- **decision** (after the owner's question why a policy changed nothing) The simulated 1.0 planner follows the
  planning policy too: the policy is passed to it in-process (`planning_lead_time_days` is internal and never
  serialized; the 1.0 wire format is unchanged). Target = max(minimum required stock, its statistical safety stock)
  + forecast demand over (lead time + coverage days) − usable stock − non-overdue deliveries in that window; the
  reason cites the policy values. Without a complete policy it keeps its old default rule and says so. When no
  offer covers the whole quantity, it orders what the largest offer can supply and says so. It transfers only from a location
  holding more than the destination's usable stock (1.0 sends no donor forecasts), at most 30% of it.
- **decision** Saving or removing a planning policy recalculates the affected pairs in the background (the
  location's pair for an override, every planned location of the resource for a default; same supersede rules as
  any run; in 2.0 the forecast is made again because its calibration depends on the policy). The page says so.
- **note** `ADMIN CREDS.txt` was removed from the repository (local commit) and credential file patterns were added
  to `.gitignore`. The file was in pushed history; history was not rewritten. The demo passwords it held should be
  rotated.
- **decision** (10.12.2026, approved by the owner, because person 2 could not do it now) Contract 2.0 on the ML side
  was written by us in person 2's repository, on a local branch `contract-v2` (their `main` untouched, nothing
  pushed; the owner pushes it for their review). It keeps their algorithms. It adds the 2.0 adapters
  (`src/ml/contract/`), splits the engine into calibration plus `plan_with_forecasts` (so `/ml/optimize` uses the
  forecasts and safety stocks we send and does not calibrate donors again), and makes the agreed fixes: expiry =
  last usable day, overdue deliveries not counted, no feasible plan = 200 with a warning, invalid data = 422. It also
  adds an optional earliest order date (the run day). Everything is listed in their `CHANGES_FOR_REVIEW.md`.
- **implementation** `-WithML` now runs contract 2.0 for both calls (`ML_SCHEMA_VERSION=2.0`,
  `ML_OPTIMIZE_CLIENT=same`). `vendor.py` pins the branch commit and fetches it from `ML_REPO_SOURCE` (a local
  clone) until it is pushed; `start.ps1` vendors again when the pinned commit changes. *(Superseded: the ML is the
  default without `-WithML`, and the code is in `ml-service/`, so `ML_REPO_SOURCE` is gone.)*
- **implementation** In 2.0 a donor's `available_stock` is the sum of its batches, expired ones included, as for the
  recipient. Before, it left expired stock out, so the ML side rejected such a donor (batches ≠ stock).
- **tested** On the owner's running instance, data kept: the morning run took 5.3 s on a fresh container and
  3.8–3.9 s after, 18/18 pairs. Forecasts are real and calibrated where a policy exists; recommendations come from
  the decision engine, not simulated. Stock, movements and ledger were unchanged. Calibrated forecast 0.3–0.5 s,
  optimize ≤ 0.012 s; `ML_TIMEOUT_SECONDS` stays 30.
- **decision** (owner's request, 10.12.2026) One-click write-off of expired stock: `GET` (preview) and `POST
  /inventory/expired-write-off` with optional `location_id`, `resource_id`, `batch_ids`. "Expired" means the expiry
  date is before today (the expiry date is the last usable day).
  - **ADJUSTMENT movements** with the note "Expired write-off", never CONSUMPTION, because expired stock is not
    demand and must not enter the forecast history.
  - **One transaction**, with the balances locked.
  - **Reserved quantity** is kept and reported.
  - **Calling it again** writes off nothing.
  - **Access:** local users at their own location only, admins anywhere.
  - **Rule alerts** are evaluated again afterwards, so the expiry alerts resolve.
  - **UI:** buttons on Inventory → Expiry (all shown, or one batch) and on "expired" alerts. A confirmation dialog
    lists the batches and quantities first.
- **decision** (owner's request, 10.12.2026) The real ML service is the default everywhere. The `ml` container is in
  `docker-compose.yml`. The backend defaults are now `ML_CLIENT=http`, `ML_SERVICE_URL=http://localhost:8001` and
  `ML_SCHEMA_VERSION=2.0`.
  - **Mock fallback:** opt-in only, with `start.ps1 -MockML` / `start.sh --mock-ml` (`docker-compose.mock.yml`), or
    `ML_CLIENT=mock` in a local `backend/.env`.
  - **Seed:** makes no simulated output. It ends with the normal daily refresh through the ML service, recorded as
    that day's run. If the ML service is unreachable, it makes no forecasts and says so.
  - **Tests:** select the mock explicitly (contract 1.0 unless a test switches).
  - **Fix:** an ML alert re-raised by a later run took that run's title and severity but kept `is_simulated`. As a
    result, alerts first raised by the mock stayed marked SIMULATED after the real model confirmed them. The flag now
    follows the latest run that raised the alert.
  - **Repair command:** `python -m app.cli fix-ml-alert-flags` unmarks unresolved ML alerts whose latest optimization
    run was real and raised alerts. Alerts that only the mock raised are listed, not changed.
  - **Plan risk text:** now also shows dropping below safety stock and expiring stock. Before, a plan made only to
    restore safety stock read "no shortage" both without and with the plan.
- **decision** (owner's request, 10.12.2026) A new demo seed: one clear example per feature, fewer alerts.
  - **Unchanged:** the mechanism (a day-by-day simulation through the real services; synthetic and labelled; runs
    only on an empty database).
  - **Wards** hold more than the 30-day planning horizon plus safety stock, so most pairs need no action.
  - **Two engineered cases:** Amoxicillin, delivered straight to the ER, has winter demand and an order not placed,
    so the ML service proposes a PURCHASE. Ceftriaxone at Surgery has a small par level, so it proposes a TRANSFER
    from central (plus a purchase for the rest).
  - **History from the ML service:**
    - The recommendations in the history are real ML outputs at past cutoffs: a purchase accepted and received, and
      a transfer rejected.
    - Their timestamps are back-dated to that day, and their alerts are resolved.
    - Without the ML service, this part is left out.
  - **Users:** demo users are created at the start, so consumption, requests and decisions are attributed to them.
  - **Small additions for back-dating (seed only):** an `ordered_at` argument on `recommendation_service.accept` and
    `request_service.approve`, and `occurred_at` on `write_off_expired`.
  - **Measured on a fresh Docker stack:**
    - 18/18 pairs; 3 pending recommendations (Amoxicillin purchase 62; Ceftriaxone transfer 23 + purchase 80).
    - 5 open alerts: an expired batch, a batch expiring soon, a delayed delivery, and 2 predicted shortages.
    - Order requests approved / rejected / waiting.
    - Ledger consistent; nothing simulated.
  - **Test:** `test_seed.py` runs the seed without ML.
- **decision** (owner's decision, 10.12.2026: "our repo should be the main source") Person 2's ML code is copied
  into this repository as `ml-service/`, so one `git clone` plus `.\start.ps1` (or `./start.sh`) runs everything.
  - **Copied:** branch `contract-v2`, commit `e32cef2`: `src/ml` with their tests, their README,
    `CHANGES_FOR_REVIEW.md` and `.gitignore`. Not copied: `.git` and the Digital Twin output
    `simulation_results.json`. `ml-service/UPSTREAM.md` records the origin, the author and that changes are now
    made here. Their repository has no license file; noted there.
  - **Not a submodule:** a submodule would keep their repository as the source and need a second fetch, and the
    branch is not pushed.
  - **Build:** `docker-compose.yml` builds `./ml-service`. The default build downloads the hash-pinned packages
    (PyPI and the PyTorch CPU index) and the pinned model (checked against its SHA-256, `docker/fetch_model.py`);
    internet is needed only at build time. If `ml-service/vendor/` holds the inputs (`python
    ml-service/docker/vendor.py`, git-ignored), the build uses those and needs no network: the opt-in for machines
    whose antivirus intercepts HTTPS from containers. `vendor.py` no longer fetches code, and `ML_REPO_SOURCE` is
    gone. `start.ps1` / `start.sh` print the `vendor.py` command when the build fails.
  - **Tested:** offline build and the stack rebuilt with the data kept (refresh-all 18/18 pairs, real ML, 7 s);
    person 2's tests in the image (29 passed); the model download and hash check on the host. The online package
    download could not be tested on this machine (its antivirus blocks HTTPS inside Docker, as before); it uses the
    same lock file that `vendor.py` downloads from successfully. *(Tested later the same day with the antivirus
    paused, on a fresh clone: 47 packages and the model downloaded and verified, `start.sh` ran end to end.)*
- **decision** (owner's report of "limited_data: only 6 backtest errors", 10.12.2026) A forecast is made from up to
  365 days of history (`FORECAST_HISTORY_DAYS`), or all there is. Before, it used 90 days, the same as the
  Forecasts page's chart range.
  - **Why:** the 2.0 calibration backtests the model in windows of the lead time's length and uses half of them for
    the safety stock. With 90 days and a 5-day lead time that left 6 errors, below the 10 it needs, so the safety
    stock fell back to the policy minimum.
  - **Applies to:** the daily refresh, recalculation and "Generate forecast". The page no longer sends its chart range
    ("Chart history" now only sets the chart). An explicit `history_days` in the API is still honoured.
  - **Measured on the owner's data:** before, 9 of 18 pairs used the institutional minimum; after, all 18 are
    calibrated from their errors (15 samples each). The run took 10 s instead of 7–8 s.
  - **Still shown:** "limited_data: 15 calibration samples; a 95.0% service level is not proven by them". The ML side
    caps calibration at 30 windows (`MAX_WINDOWS`), half for tuning, so at most 15 errors. Its rule needs
    samples × (1 − service level) ≥ 5, which 15 samples never meet above a 67% service level. So with the current
    ML code this note is on every calibrated forecast. It is an honest caveat, not an error. Left as it is.
  - **Test:** `test_forecast_sends_up_to_a_year_of_history_by_default`.
- **decision** (owner's report from a second machine, 10.12.2026: real forecasts next to SIMULATED recommendations
  and alerts) A daily run made by the mock no longer counts as today's run once the real ML is configured.
  - **Cause, reproduced on a fresh clone:** a first start with `-MockML` made today's daily run with the mock. A
    normal start later the same day found today's run done and did not repeat it. Forecasts made by hand afterwards
    were real, but the recommendations and alerts stayed simulated until the next day. A normal first start was
    already clean (nothing simulated). The seed never uses the mock.
  - **Fix:** the scheduled run re-opens today's row when it was simulated and the current client is real. After a
    real run for a pair, the mock's unresolved ML alerts for that pair that the real run did not raise again are
    resolved. Pending simulated recommendations are superseded by the normal rules. Labels stay truthful: nothing
    the mock made is relabelled as real.
  - **Also fixed (found while reproducing):** after the backend container was recreated (for example on switching
    between `-MockML` and a normal start), nginx kept the old backend address and answered 502, so `start.ps1`
    waited 10 minutes. nginx now resolves `backend` through Docker's DNS every 10 s.
  - **Test:** `test_daily_run_made_by_the_mock_is_redone_with_the_real_ml`.
- **implementation** (10.12.2026) Documentation rewritten from the code: README (quick start, demo data,
  configuration table, troubleshooting), new [ARCHITECTURE.md](ARCHITECTURE.md) and [USER_GUIDE.md](USER_GUIDE.md).
  Older entries above were kept and marked *(Superseded: ...)* where the code has changed since.
- **implementation** (10.12.2026) `docker-compose.yml` now also passes `FIRST_ADMIN_NAME`, `EXPIRY_WARNING_DAYS`,
  `CURRENCY` and `LOGIN_FREE_ATTEMPTS` to the backend, with the same defaults as the backend settings; before, Docker
  always used the defaults. Listed (commented) in `.env.example`.
