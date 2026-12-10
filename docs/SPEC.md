# FirstAId — technical spec

> **Original specification** (English summary), kept as it was written at the start. The app has grown since: sign-in
> and roles, local users and order requests, notifications, planning policies, the daily refresh, contract 2.0 and the
> ML service in `ml-service/`. Where this differs from the code, see [ARCHITECTURE.md](ARCHITECTURE.md) for how it
> works now and [DECISIONS.md](DECISIONS.md) for what changed and why; both win over this file.

Role: implement person 1's part — DB, resources & inventory, suppliers, procurement, backend REST API, dashboard frontend, and integration with the ML component through a defined interface. ML algorithms/optimization are person 2's job: do NOT implement them; provide a stable documented interface + mock.

Goals: track medical resources; current stock per location and batch; history of receipts, consumption and other stock changes; suppliers, prices, lead times; expected deliveries; show ML consumption forecasts; show alerts and procurement suggestions; accept/modify/reject suggestions; central dashboard.

## 2. Stack
Backend: Python 3.12+, FastAPI, SQLAlchemy 2.0, Pydantic 2, Alembic, PostgreSQL. Frontend: React, TypeScript, Vite, Recharts, Tailwind as needed. Dev: Docker, Docker Compose, Git. Backend/frontend clearly separated; frontend talks only to REST/JSON. Modular monolith. ML module = separate logical component called via a clear interface; first a Python module in the same project, extractable to a separate service later without changing the rest.

## 3. Resources
Only two categories now: MEDICINE and MEDICAL_EQUIPMENT. Do NOT implement reagents, blood, medical material now, but the architecture must allow adding them without big refactor. Shared catalog `resources` + separate specific tables (no giant table).

## 4. Database
- 4.1 organizations: id, name, organization_type, address, created_at. One demo org for MVP, model supports many.
- 4.2 locations: id, organization_id, name, location_type, address.
- 4.3 resources: id, name, code, category (MEDICINE|MEDICAL_EQUIPMENT), unit, description, is_active, created_at, updated_at.
- 4.4 medicines: resource_id (PK+FK), active_ingredient, strength, pharmaceutical_form, atc_code (optional).
- 4.5 medical_equipment: resource_id (PK+FK), manufacturer, model, serial_number (opt), capacity (opt), equipment_status.
- 4.6 batches: id, resource_id, batch_number, expiry_date, received_at, supplier_id. Every medicine with expiry is tracked per batch. Equipment: batches/expiry not required.
- 4.7 inventory_balances: id, location_id, batch_id (nullable), resource_id, quantity, reserved_quantity, updated_at. Fast lookup by resource/location/batch. Unique constraint: no duplicate (location, resource, batch). available_quantity = quantity - reserved_quantity.
- 4.8 stock_movements: id, resource_id, batch_id (nullable), location_id, movement_type, quantity, reference_id (opt), created_at, note. Types: RECEIPT, CONSUMPTION, TRANSFER_IN, TRANSFER_OUT, ADJUSTMENT, RETURN. Every balance change has a movement. Transfer is NOT consumption: TRANSFER_OUT at source + TRANSFER_IN at destination. KEY RULE: movement insert and balance update in the SAME SQL transaction; any failure rolls back everything. History records must not be edited/deleted arbitrarily.
- 4.9 consumption_records: id, resource_id, location_id, date, quantity, source, created_at. Real consumption used for ML forecasting; may link to the stock_movement. Not every outflow is consumption; transfers must not add to consumption history.
- 4.10 suppliers: id, name, tax_id, email, phone, address, is_active.
- 4.11 supplier_offers: id, supplier_id, resource_id, unit_price, available_quantity, lead_time_days, minimum_order_quantity, last_updated_at.
- 4.12 expected_deliveries: id, supplier_id, resource_id, quantity, ordered_at, expected_date, actual_received_at (nullable), status (PENDING, IN_TRANSIT, RECEIVED, DELAYED, CANCELLED). Not physical stock; balances change only on actual receipt.
- 4.13 forecasts: id, resource_id (nullable), location_id (nullable), category_code (nullable), horizon_days, forecast_date, predicted_quantity, lower_bound (nullable), upper_bound (nullable), model_name, model_version, generated_at. Must support forecasting per resource OR per demand category (history may only exist at category level).
- 4.14 alerts: id, resource_id (nullable), location_id (nullable), alert_type, severity, title, description, status, created_at, resolved_at (nullable). Types: PREDICTED_SHORTAGE, EXPIRING_SOON, EXCESS_STOCK, SUPPLIER_DELAY, DEMAND_SPIKE, INSUFFICIENT_CAPACITY.
- 4.15 recommendations: id, resource_id, destination_location_id, source_location_id (nullable), supplier_id (nullable), recommendation_type (PURCHASE|TRANSFER), suggested_quantity, safety_stock, order_by, reason, expected_impact, status (PENDING, ACCEPTED, MODIFIED, REJECTED, COMPLETED), created_at, updated_at. Accepting a purchase must NOT increase stock; it creates a purchase order record. Stock changes only when goods are received.

## 5. Backend structure
`backend/app/{main.py, core/{config,database}.py, models/…, schemas/…, api/v1/…, services/…, integrations/ml_client.py}, migrations/, tests/, requirements.txt, Dockerfile`. models = SQLAlchemy; schemas = Pydantic; api = HTTP; services = business logic; integrations = external/ML; core = config + DB. No full business logic in endpoints. Dependency injection for DB sessions and config.

## 6. REST API (prefix /api/v1, proper methods, status codes, validation)
- Resources: GET /resources (filter category, name, is_active), POST /resources, GET/PUT /resources/{id}, DELETE /resources/{id} = deactivate.
- Locations: GET /locations, POST /locations, GET /locations/{id}.
- Inventory: GET /inventory, GET /inventory/{resource_id}, POST /inventory/receipts, POST /inventory/consumption, POST /inventory/transfers, POST /inventory/adjustments, GET /inventory/expiring, GET /inventory/movements. Filters: location, category, resource, expiry.
- Suppliers: GET/POST /suppliers, GET /suppliers/{id}, GET/POST /supplier-offers.
- Deliveries: GET/POST /deliveries, PATCH /deliveries/{id} (status), POST /deliveries/{id}/receive (update balances + history in one transaction).
- Procurement: GET/POST /procurement, GET /procurement/{id}. Accepting a recommendation creates a procurement record.
- Forecasts: GET /forecasts, GET /forecasts/{resource_id}, POST /forecasts/generate (backend prepares input, calls ML, stores results).
- Alerts: GET /alerts, PATCH /alerts/{id}.
- Recommendations: GET /recommendations, GET/PATCH /recommendations/{id}, POST /recommendations/{id}/accept, POST /recommendations/{id}/reject. Validate quantity, supplier and location on accept/modify.
- Dashboard: GET /dashboard/summary -> active resource count, total stock value (if prices), alert count, purchase suggestion count, resources at shortage risk, resources expiring soon, latest stock movements.

## 7. ML integration (mandatory interface)
Person 2 builds: consumption forecasting, seasonality, future needs, safety stock, shortage/excess risk, procurement optimization, supplier comparison, redistribution. Don't assume an algorithm; interface must be model-agnostic. Two logical ops: Forecasting and Optimization.
- 7.1 Forecast request (POST /ml/forecast): request_id, series{resource_id, category_code, aggregation_level, measurement_type, unit, source}, location_id, historical_observations[{date, quantity}], forecast_horizons, context{seasonal_factors, epidemiological_factors, patient_count, planned_interventions}, inventory{current_stock, reserved_stock, expected_deliveries, lead_time_days}. Rules: resource_id may be null (category forecast); category_code may be null; context may have missing values; missing != zero; observations time-ordered; send only relevant data; ML must not assume all context exists.
- 7.2 Forecast response: request_id, series, forecast[{horizon_days, predicted_quantity, lower_bound, upper_bound}], model{name, version}, generated_at. Backend: prepare data, call ML, validate, store in forecasts, return to frontend.
- 7.3 Optimization request (POST /ml/optimize): request_id, resource, location, forecast, inventory, supplier_offers, other_locations.
- 7.4 Optimization response: request_id, recommendations[…], model, generated_at. Backend validates, stores in recommendations, links to resources/locations, lets user accept/modify/reject. ML must never change stock or create purchases.
- 7.5 Mock: MockMLClient implementing the same interface, clearly labelled simulated, never presented as real. Interface: `class MLClient: async forecast(request); async optimize(request)`. Files: integrations/ml_client.py, mock_ml_client.py, http_ml_client.py. Start with mock; switch to HTTP via config (ML_SERVICE_URL) without changing endpoints/business logic.

The agreed contract (with the DECISIONS improvements) is in [ML_CONTRACT.md](ML_CONTRACT.md).

## 8. Frontend (simple, modern dashboard)
- 8.1 Dashboard: total resources, total stock, alerts, purchase suggestions, consumption forecast, latest stock movements.
- 8.2 Inventory table: resource name, category, location, current qty, available qty, batch, expiry; search + filters.
- 8.3 Resources: view/manage medicines and equipment; create form shows category-specific fields.
- 8.4 Forecasts: charts; pick resource and location; historical consumption; forecast 7/14/30; confidence intervals when available.
- 8.5 Alerts & Recommendations: shortage risk, excess stock, expiring, delivery delays, purchase and redistribution suggestions; accept / modify / reject.
- 8.6 Suppliers & Procurement: suppliers, offers, orders, expected deliveries.

## 9. Demo data (seed)
One demo org; 2–3 locations; several medicines; several devices; medicine batches with different expiry dates; multiple suppliers; offers with different prices and lead times; receipt + consumption history; expected deliveries; sample alerts; sample ML forecasts; sample optimization recommendations. Mutually consistent: sum of history equals current balances from a clearly defined opening state. Synthetic data OK.

## 10. Quality rules
SQLAlchemy 2.0 style + Pydantic 2; Alembic for all schema changes; no business logic in frontend; not all logic in endpoints; transactions for stock changes; prevent negative stock; prevent duplicate receipt / delivery confirmation; expected deliveries not physical stock; don't edit/delete history arbitrarily; distinguish consumption from transfer; validate all input; proper HTTP codes; no hardcoded config/secrets, use env vars; document API via OpenAPI/Swagger; basic tests for business logic and API; no real ML; don't invent data or present mock as real; don't overcomplicate; no unlisted features without approval.

## 11. Out of scope
Real ML/training, advanced optimization, eFaktura/eOtpremnica, real supplier or other-institution integrations, clinical decisions, complex roles/permissions, microservices, distributed events.

## 12. Phases
1. Project setup: backend, frontend, PostgreSQL, Docker Compose, DB connection, Alembic.
2. Database: all models, relations, indexes, constraints, first migration, seed.
3. Inventory backend: resource CRUD, locations, receipt, consumption, transfers, adjustments, history, expiry view.
4. Suppliers & procurement: suppliers, offers, expected deliveries, purchase records, receipt confirmation.
5. ML integration: Pydantic ML schemas, MLClient, MockMLClient, forecast generation endpoint, optimization endpoint, store results, document backend–ML contract.
6. Alerts & recommendations: store/view alerts, store recommendations, accept/modify/reject, create purchase order on accept.
7. Frontend: dashboard, resources, inventory, forecasts, alerts & recommendations, suppliers & procurement.
8. Testing: API, transactions, stock consistency, ML interface, frontend–backend integration, full flow receipt -> recommendation.

## 13. Acceptance scenario (no manual DB edits)
Create medicine -> create supplier -> add supplier offer -> record receipt -> system creates batch, updates balance, logs movement -> record consumption -> balance + history updated -> backend prepares history for ML -> mock returns 7/14/30 forecast -> backend stores it -> optimization mock returns purchase or transfer suggestion -> backend stores it -> user sees it on dashboard -> can accept/modify/reject -> accepting creates purchase order -> stock changes only on actual receipt. Same basic flow for medical equipment per its data model.

## 14. Working style
Review repo; propose plan; report DB design issues (esp. stock_movements vs inventory_balances consistency); check ML API genericity. Implement phase by phase. After each phase: what was built, files created/changed, run relevant tests, report problems. Never claim done unless tested. For undefined technical decisions pick the simplest robust option and document it.
