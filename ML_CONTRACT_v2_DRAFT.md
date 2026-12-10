# Backend ↔ ML component contract — proposed version 2.0

**Status: proposal for agreement, not an implemented interface.** Based on `ML_CONTRACT.md` v1.0 and the MediSight prototype. The existing v1.0 file remains unchanged. Once agreed, update both Pydantic schemas, backend persistence/validation, mock client, HTTP client and contract tests together.

## 1. Operations

- `POST /ml/forecast`: produces daily demand forecasts, requested cumulative forecasts and, when planning inputs are available, adaptive calibration and safety stock.
- `POST /ml/optimize`: uses the stored forecast and inventory snapshot to propose purchases and transfers, without changing stock or creating orders.

Keep `MLClient.forecast()` and `MLClient.optimize()`; keep mock/HTTP switching. Version 2.0 is a breaking revision because optimization requires additional data and purchase proposals no longer require a supplier. Do not enable v2 until both sides support it. Keep v1 forecast operational during migration.

## 2. Shared semantics

- Echo `request_id` exactly. `schema_version` is `"2.0"` in v2 messages. Dates are ISO dates; timestamps timezone-aware ISO 8601. Unknown is null, not zero. Quantities are nonnegative, finite and use the same unit at every location. MVP purchase/transfer quantities are whole units.
- MVP supports DAILY consumption series for consumable resources, with at least 28 consecutive **completed** days. Weekly series, reusable equipment utilization, and mixed-unit category aggregation are not supported by the current planning engine. Return 422 for unsupported requests instead of fabricating results.
- The planning date `as_of_date` is the end-of-day snapshot date. History ends on that date, and forecast index 0 refers to the following day. For the MVP, backend must supply stock at the same cutoff; do not pass partial-day consumption as a full day or pair stale forecasts with a newer stock snapshot without an explicit alignment/reforecast step.
- `available_stock` excludes reserved quantities but includes any recorded expired unreserved quantities if they are present in `batches`; simulator excludes expired stock. For expiry-tracked resources, sum of batch available quantities equals available_stock. Never subtract reservations twice. For untracked expiry, `batches: []` is allowed.
- Only active, open, future expected deliveries enter the simulation. Exclude cancelled/received orders; flag overdue orders separately. Delivery occurs before daily consumption; expiry is treated as the first unusable day. Agree this date convention with the backend. Incoming lots currently have unknown expiry in the optimizer; projected waste is incomplete, and no expiry benefit is guaranteed.
- `lead_time_days` represents planning replenishment time (positive integer), supplied by the institution or estimated from historical replenishment records, not a live supplier offer. If unknown, forecasting may proceed, but optimization must not invent it.
- `criticality` is LOW/MEDIUM/HIGH/CRITICAL. `minimum_required_stock` is a nonnegative institution-defined safety-stock floor, not an additional independently locked reserve. `coverage_days` is the requested number of days covered after procurement arrival (default 7, a prototype policy). `tracks_expiry` is a boolean.
- Criticality service-level targets and empirical safety stocks are planning estimates, not guarantees. `limited_data` and fallback method must remain visible. Unknown policy values are not silently replaced with fictional defaults.
- Recommendations always require human review. `model.is_simulated` distinguishes mock output from actually executed models/algorithms; synthetic demo inputs and hypothetical impact must be labeled separately.

## 3. Forecasting

Retain the v1 request fields: `schema_version`, `request_id`, `frequency`, `series`, `location_id`, `historical_observations`, `forecast_horizons`, `context`, `inventory`, `metadata`. In v2 add:

```json
{
  "as_of_date": "2026-12-09",
  "planning_policy": {
    "criticality": "HIGH",
    "minimum_required_stock": 10,
    "coverage_days": 7,
    "tracks_expiry": true
  }
}
```

`inventory.lead_time_days` is the supplier-independent planning lead time. `planning_policy` and lead time can be null for forecast-only requests (e.g. organization aggregates); output raw forecast with calibration unavailable. The planning engine currently supports lead time 1–30 days. For inventory optimization, request [7,14,30]; use 30 daily steps for calibration and forecasting, even if fewer cumulative horizons are requested. Context covariates are retained but not used by the current Chronos-Bolt implementation.

### Forecast response additions

Retain the v1 response envelope and one `forecast` point per requested horizon. The cumulative `predicted_quantity` is the sum of the selected daily point forecasts (raw or corrected); P50 is a point estimate, not a guaranteed mean. Cumulative lower/upper bounds remain null until calibrated for cumulative demand. Do not sum daily quantiles as cumulative bounds.

Illustrative **partial response** (arrays shortened here only; real response contains 30 daily values):

```json
{
  "metadata": {
    "forecast_date": "2026-12-10",
    "daily_forecast": [24.0, 25.0, 26.0],
    "raw_daily_forecast": [23.5, 24.5, 25.5],
    "calibration": {
      "alpha": 1.0,
      "historical_bias": 0.5,
      "backtesting_windows": 30,
      "lead_time_days": 4,
      "criticality": "HIGH",
      "minimum_required_stock": 10,
      "safety_stock": 12,
      "reorder_point": 109,
      "safety_stock_details": {
        "safety_stock": 12,
        "statistical_stock": 12,
        "service_level": 0.99,
        "sample_size": 15,
        "method": "EMPIRICAL_ERROR_QUANTILE",
        "limited_data": true
      }
    },
    "warnings": []
  }
}
```

The numbers are illustrative, not benchmark results. When calibration cannot run because policy or lead time is unknown, `calibration: null` and a warning are returned, and `daily_forecast` equals the raw series. With sufficient history but few calibration windows, use the existing algorithm's institutional minimum fallback and flag limited data. Do not claim calibrated uncertainty for corrected daily forecasts. Raw daily quantiles may be retained as optional diagnostic metadata, explicitly labeled raw.

**Backend persistence requirement:** store the complete daily series, forecast start date, calibration, policy inputs, scope (organization/resource/location), model and request ID together, not just the 7/14/30 cumulative rows. This may be a JSON column or a separate forecast-run record. Do not mix different forecast runs.

## 4. Optimization request

Keep the v1 `resource`, `location`, `forecast`, `inventory`, `batches`, `other_locations`, `metadata` and `as_of_date`. Add the same `planning_policy` object. Ignore/deprecate `supplier_offers` for this MVP.

The `forecast` object retains `frequency`, `forecast_date`, `points`, `model`, `request_id`; add `daily_forecast` and `calibration` (same content as persisted forecast metadata). Do not rerun recipient forecasting on every optimization request. Forecast must be for the requested resource/location and the same cutoff. Calibration lead time, criticality and minimum stock must match current planning policy. If mismatched, obtain a new forecast; do not reuse stale safety stock. For the agreed MVP use 30 daily steps.

For each `other_locations` entry, retain `location_id`, `name`, `available_stock`, and add:

```json
{
  "location_id": 2,
  "name": "Central Pharmacy Warehouse",
  "available_stock": 100,
  "forecast_date": "2026-12-10",
  "daily_forecast": [10, 10, 10],
  "safety_stock": 10,
  "batches": [
    {"batch_id": 20, "expiry_date": "2027-10-01", "available_quantity": 100}
  ],
  "expected_deliveries": []
}
```

This is an illustrative excerpt: the actual daily series must cover at least the recipient forecast horizon. Backend must supply a same-date forecast and safety stock from the donor's own matching calibrated forecast and inventory snapshot. Include forecast request ID/calibration provenance when available. Missing/invalid donor information means skip the donor and explain why, not assume excess stock. All locations must belong to the same organization and refer to exactly the same resource and unit. MVP transfers are assumed immediate, without cost; expiry-tracked transferred lots must remain usable over the recipient forecast horizon. Do not use this algorithm for blood transfers without separate clinical compatibility and transport validation.

## 5. Optimization response

Retain the v1 response envelope, `recommendations`, `alerts`, `model`, `generated_at`, `metadata`.

- PURCHASE: `supplier_id: null`, `source_location_id: null`. Supplier selection is outside ML. Keep `suggested_quantity > 0`, `resource_id`, `destination_location_id`, `safety_stock`, `order_by`, `reason`, `expected_impact`.
- TRANSFER: valid distinct `source_location_id`, `supplier_id: null`. Include selected batch IDs and quantities in `expected_impact` or an agreed structured field; backend validates availability again on acceptance.
- `order_by` is the theoretical latest ordering date and may be in the past. `recommended_order_date`, `expected_arrival`, `urgent`, and coverage dates can be stored in `expected_impact` for MVP. If too late, alert and require human review, not a fictitious on-time delivery.
- Empty recommendations are allowed when no action is needed or when no feasible action can be generated. Distinguish the cases using warnings and alerts. Preserve the existing alert enum; represent other detailed findings in metadata rather than inventing unsupported alert types.
- Include `metadata.initial_risk`, `metadata.final_risk`, `metadata.expected_impact`, `metadata.warnings`, `metadata.skipped_locations`, and optionally `metadata.reorder_point`. Timeline and impacts are conditional on forecast assumptions and on execution of all recommended actions, not guaranteed risk probabilities. Include only calculated metrics, not invented costs or probability reductions.
- Combined transfers and purchases are one plan: if a user accepts only part, or inventory changed, recompute/revalidate the remaining actions. No automatic transfer or order execution.

**Backend acceptance change:** remove the requirement that ML select a supplier. If a purchase order still requires a supplier, the user chooses one before order creation; otherwise keep the purchase proposal pending. Do not create a supplier-less order that violates existing business rules. Revalidate quantities, batches, permissions and stock on acceptance. Stock increases only upon receipt.

## 6. Errors and integration

Retain v1 422 for unsupported/invalid inputs and backend 502 for invalid upstream responses. Optimization requires valid calibrated forecast, inventory, policy and lead time. Missing donor data is nonfatal; missing recipient planning data is not. Retain `ML_CLIENT=http` and configurable `ML_SERVICE_URL` and `ML_TIMEOUT_SECONDS`. Measure full calibration runtime including cold start before choosing timeout; warm model at startup or cache calibration by resource/location/history cutoff/policy/model. Run forecast separately from optimization to avoid repeating calibration unnecessarily.

### Migration checklist

1. Agree on this draft and date/stock/expiry conventions.
2. Update backend `app/schemas/ml.py`, persistence, recommendation acceptance, mock and response validation; update contract tests and examples.
3. Update ML `schemas.py` and `/ml/forecast` to return/store adaptive calibration, keeping v1 working during migration if needed.
4. Add `/ml/optimize`, consuming persisted recipient/donor forecasts via existing inventory, redistribution and procurement functions. Refactor the orchestrator to avoid unnecessary forecasting.
5. Test HTTP end-to-end with normal, no-action, urgent, missing-history, missing-policy, stale-forecast, donor-missing, transfer+purchase and mock-vs-real cases. Verify partial recommendation acceptance and inventory changes.
6. Keep reusable equipment, clinical blood transfers, variable lead times, expiry of new deliveries and network-wide simultaneous optimization outside current supported MVP until implemented and validated.
