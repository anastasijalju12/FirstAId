# Changes on branch `contract-v2` (for review)

These changes were written on the backend side, because the FirstAId backend needed contract 2.0 before you could
get to it. They are on a separate branch made from `main` at e30ee09, and nothing on `main` was touched. Please review
them as you would a pull request. Everything is open to change; the parts that change behaviour are marked
**behaviour**.

The contract itself is in the FirstAId repository, in `docs/ML_CONTRACT.md` (section "Contract 2.0"). It follows the
answers we agreed on 10.12.2026.

## 1. New: `src/ml/contract/` (adapters, no algorithms)

| File | What it does |
|---|---|
| `schemas_v2.py` | Pydantic models of the 2.0 requests (unknown fields ignored; null = unknown) |
| `forecast_v2.py` | `POST /ml/forecast` for 2.0. With a planning policy and lead time it calls your `calibrate_resource` (30 days, at most 30 backtest windows). It returns `daily_forecast` (adaptive), `raw_daily_forecast`, `calibration` (alpha, bias, windows, safety stock with its details, reorder point) and `warnings`. Without a policy it is the plain `predict_demand` forecast, with `calibration: null` and a warning. `forecast_date = as_of_date + 1`, and the horizon totals are sums of the daily values. Cumulative bounds stay null. |
| `optimize_v2.py` | `POST /ml/optimize` for 2.0. It checks the request, converts it to your engine's inputs, calls `plan_with_forecasts` (below) and maps the result into the contract envelope. Details are in section 4. |
| `errors.py` | `ContractError`, which becomes HTTP 422 with its message |

## 2. `main.py`

- `/ml/forecast` picks the request model by `schema_version`. The 1.0 code path is your original function, unchanged
  (it is now called `forecast`, and the route is `forecast_endpoint`). An unknown version gives 422.
- New `POST /ml/optimize` (2.0 only).
- The model is loaded at startup (FastAPI lifespan), and the new `GET /ready` answers 503 until it is loaded and 200
  after. The FirstAId container uses `/ready` for its health check.

## 3. Changes in your modules

1. **`decision_engine/engine.py` (refactor, no behaviour change):** steps 3–9 of `analyze_resource` moved into a new
   function, `plan_with_forecasts(...)`. It takes forecasts that are already calibrated: the recipient's daily forecast
   and safety stock, and a list of donors with theirs. `analyze_resource` calibrates as before and then calls it, so
   its result is the same, plus one new key, `procurement`. `/ml/optimize` calls `plan_with_forecasts` directly,
   because the backend already sends each donor's forecast and safety stock from the same morning run. That way donors
   are not calibrated a second time, and every location uses one cutoff.
2. **Behaviour: the expiry date is the last usable day**, as agreed. A batch with expiry 12.12 is usable on 12.12 and
   expired from 13.12.
   - `risk/inventory_risk.py`: during the simulation a lot expires when `expiry < current_date` (was `<=`). At the
     start, lots with `expiry <= as_of_date` are still removed, because the first planned day is `as_of_date + 1`.
   - `optimization/redistribution.py`: a batch can be transferred if it is usable through the horizon,
     `expiry >= expiry_limit` (was `>`).
   - `simulation/digital_twin.py`: `expiry < current_date` (was `<=`).
3. **Behaviour (opt-in): `optimization/procurement.py` has a new parameter, `earliest_order_date`.** The default is
   `as_of_date`, so the behaviour is as before. The backend plans after the cutoff day has ended (the morning run on
   `as_of_date + 1`), so the earliest real order is that day. `/ml/optimize` passes `as_of_date + 1`, so the expected
   arrival and the urgency flag match reality. Without it, an order "placed" on the cutoff day would arrive one day too
   early in the simulation.
4. **`forecasting/chronos_model.py`:** `MODEL_NAME` can come from the `CHRONOS_MODEL_DIR` environment variable, for
   example a local copy of the weights inside a container. The default is the Hugging Face id, as before.

## 4. How `/ml/optimize` maps your engine to the contract

- The recipient's `daily_forecast` and `safety_stock` come from `forecast.daily_forecast` and
  `forecast.calibration.safety_stock`. The lead time comes from `inventory.lead_time_days`, which is the planning
  policy's. Coverage and `tracks_expiry` come from the policy.
- Donors: `other_locations` that have a forecast from the same cutoff. A donor without one is skipped with the reason
  "No forecast at the cutoff."; a donor whose forecast is from another day is skipped with "Forecast from another
  cutoff." Your `optimize_redistribution` still decides how much each donor can give safely.
- **PURCHASE** is sent with `supplier_id: null`, because the user chooses the supplier when accepting.
  - `order_by` = your `recommended_order_date`.
  - `expected_impact` = `arrives_by`, `planning_lead_time_days`, `coverage_end_date`, `coverage_truncated`, `urgent`.
- **TRANSFER**: `expected_impact.batches = [{batch_id, quantity}]` (from your `take_batches`) and
  `donor_remains_safe`. `order_by` = `forecast_date`, which is the day of the run.
- `metadata`:
  - `initial_risk` and `final_risk`, each with `stockout_date`, `shortage_quantity`, `below_safety_date`,
    `expired_quantity` and `initial_usable_stock`;
  - `expected_impact` (your dict);
  - `warnings` (yours, plus the adapter's);
  - `skipped_locations`;
  - `reorder_point`.
- **Alerts:** `PREDICTED_SHORTAGE` when the simulation without action has unmet demand. The description says when and
  how much, and whether the plan covers it.
  - Severity is **CRITICAL** when the shortage is not covered in time (unmet demand remains within the period the
    order covers, or no plan was feasible), or when the resource is CRITICAL. Otherwise it is **HIGH**.
  - When the purchase covers the shortage but arrives after stock has already fallen below the safety stock (your
    `urgent` flag), the description says so and asks for urgent review. The warning `URGENT_REVIEW: …` is added
    as well.
- **Overdue deliveries** are not counted as arriving, and a warning names them. A delivery counts as overdue if it is
  flagged `overdue`, or its date is on or before the cutoff.
- **Errors:**
  - Insufficient or invalid data gives **422** with a message. Examples: missing daily forecast, calibration or lead
    time; a calibration for another policy; batches that do not add up to the stock; reusable `MEDICAL_EQUIPMENT`.
  - A missing planning policy gives **200** with an empty plan and a warning.
  - "No feasible procurement quantity found." gives **200** with an empty plan, a warning, the initial risk and a
    CRITICAL alert when a shortage is predicted.
  - Valid data with no risk gives an empty plan and the warning "No action needed".

## 5. Tests

- **New:** `src/ml/tests/test_contract_v2.py` and `test_conventions.py`, plus `pytest.ini` and `conftest.py`, 29 tests.
  Run them with `cd src/ml && pytest`.
  - The four 2.0 examples in `tests/contract_examples/` are copies of the ones in FirstAId's `docs/ML_CONTRACT.md`.
    The responses are checked with the same rules the backend applies.
  - The tests use a deterministic stand-in for Chronos. `test_real_model_forecast_v2` uses the real model when
    `CHRONOS_MODEL_DIR` points to the weights.
  - `tests/test_chronos.py` and `tests/test_forecast_api.py` are manual scripts (they need matplotlib, a download or a
    running service), so pytest ignores them.
- **Your evaluation scripts:** all 7 pass. Three expected values changed only because of the expiry convention: 5 units
  with expiry 2026-11-06 are now used on that day.

| Script | Expected value | Old | New |
|---|---|---|---|
| `test_inventory_risk.py` | first shortage | 11-10 | 11-11 |
| | expired | 5 | 0 |
| | unmet | 30 | 25 |
| `test_procurement.py` | quantity | 42 | 37 |
| | baseline unmet | 30 | 25 |
| | unmet before late arrival | 5 | 0 |
| `test_redistribution.py` | original purchase | 42 | 37 |
| | final purchase | 22 | 17 |

  I checked the old values against `main` (they pass there) and the new ones on this branch.
- **Digital Twin:** it runs and passes its consistency checks with the new convention, in about 11 s.
  `simulation_results.json` was **not** regenerated, so your committed results stay as they were. With the new
  convention, expired stock is 11 instead of 28 for every strategy, and the MEDISIGHT fill rate is 100.0 instead of
  99.54. Note that a received batch now keeps one more usable day (expiry = arrival + `SHELF_LIFE`, usable through
  that day). Use `SHELF_LIFE - 1` if you want the old physical shelf life.

## 6. `requirements.txt`

It now lists pinned direct dependencies: CPU torch, chronos-forecasting, transformers, fastapi, uvicorn, pydantic,
plus pytest and httpx for the tests. These are the versions the FirstAId container is built and tested with.

## Open points for you

1. **`earliest_order_date`:** is ordering on `as_of_date + 1` right for your intended use, and should it be the default?
2. **Engine reason texts** are generic ("Additional procurement is needed…"). The adapter appends the dates. Rewrite
   them if you want different wording.
3. **Calibration cost:** each 2.0 forecast with a policy makes about 31 model calls (30 backtest windows plus the final
   one). Measured timings are in the FirstAId report.
