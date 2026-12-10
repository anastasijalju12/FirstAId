"""POST /ml/optimize, contract 2.0: a thin wrapper around decision_engine.engine.plan_with_forecasts.

The backend sends the recipient's and every donor's daily forecast and safety stock, made by /ml/forecast at the
same cutoff, so nothing is calibrated again here. This module only checks the request, converts it to the engine's
inputs, and maps the engine's result into the contract envelope:

* PURCHASE without a supplier (the user chooses one when accepting);
* TRANSFER with expected_impact.batches = [{batch_id, quantity}] and donor_remains_safe;
* metadata: initial/final risk, expected impact, warnings, skipped donors, reorder point;
* PREDICTED_SHORTAGE alert when the simulation predicts unmet demand without action.

Overdue deliveries are not counted as arriving. Valid data with no feasible action gives 200 with an empty plan and a
warning (and an alert where a shortage is predicted); insufficient or invalid data gives 422 (ContractError)."""

from datetime import datetime, timedelta, timezone

from contract.errors import ContractError
from contract.schemas_v2 import OptimizationRequestV2
from decision_engine.engine import plan_with_forecasts
from risk.inventory_risk import simulate_inventory

SCHEMA_V2 = "2.0"
MODEL = {"name": "medisight-decision-engine", "version": "2.0", "is_simulated": False}
NOT_PLANNED_CATEGORIES = {"MEDICAL_EQUIPMENT"}  # reusable equipment: capacity planning, not consumption


def _batches(batches):
    return [
        {
            "batch_id": b.batch_id,
            "batch_number": b.batch_number,
            "expiry_date": b.expiry_date.isoformat() if b.expiry_date else None,
            "available_quantity": b.available_quantity,
        }
        for b in batches or []
    ]


def _arriving(deliveries, as_of_date, warnings, where):
    """Open deliveries the plan may count on: overdue ones (flagged by the backend, or dated on or before the
    cutoff) are left out, with a warning."""
    kept, overdue = [], []
    for d in deliveries or []:
        if d.overdue or d.expected_date <= as_of_date:
            overdue.append(d)
        else:
            kept.append({"expected_date": d.expected_date.isoformat(), "quantity": d.quantity})
    if overdue:
        ids = ", ".join(str(d.delivery_id) for d in overdue if d.delivery_id is not None) or "without id"
        warnings.append(f"Overdue deliveries {where}({ids}) are not counted as arriving.")
    return kept


def _risk(result):
    return {
        "stockout_date": result["first_shortage_date"],
        "shortage_quantity": result["total_unmet_demand"],
        "below_safety_date": result["first_below_safety_date"],
        "expired_quantity": result["total_expired_quantity"],
        "initial_usable_stock": result["initial_usable_stock"],
    }


def _envelope(request, recommendations, alerts, warnings, **metadata):
    return {
        "schema_version": SCHEMA_V2,
        "request_id": request.request_id,
        "recommendations": recommendations,
        "alerts": alerts,
        "model": MODEL,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "metadata": {"warnings": warnings, **metadata},
    }


def _shortage_alert(request, initial, final, criticality, urgent=False, covered_until=None, procurement=None):
    """urgent: a regular purchase arrives after the first risk, i.e. after stock falls below the safety stock or
    runs out (or none is possible in time). CRITICAL when the shortage itself is not covered in time."""
    if initial["stockout_date"] is None:
        return []
    unit = request.resource.unit
    text = (f"Forecast-based estimate: about {initial['shortage_quantity']:.0f} {unit} of demand unmet from "
            f"{initial['stockout_date']} without action.")
    covered = final is not None and (
        final["stockout_date"] is None or (covered_until is not None and final["stockout_date"] > covered_until))
    if final is None:
        text += " No feasible plan was found: urgent human review."
    elif not covered:
        text += (f" Even with the proposed plan about {final['shortage_quantity']:.0f} {unit} remain unmet from "
                 f"{final['stockout_date']}: a regular purchase arrives too late, urgent human review.")
    else:
        text += " The proposed plan covers the shortage if every action is carried out"
        text += (f" (demand until {covered_until}; later needs are planned by the next daily run)."
                 if final["stockout_date"] is not None else ".")
        if urgent and procurement and procurement.get("expected_arrival"):
            text += (f" Stock stays below the safety stock from {procurement['first_risk_date']} until the purchase "
                     f"arrives on {procurement['expected_arrival']}: urgent human review.")
    return [{
        "alert_type": "PREDICTED_SHORTAGE",
        "severity": "CRITICAL" if criticality == "CRITICAL" or not covered else "HIGH",
        "resource_id": request.resource.resource_id,
        "location_id": request.location.location_id,
        "title": f"Predicted shortage of {request.resource.name} at "
                 f"{request.location.name or request.location.location_id} from {initial['stockout_date']}",
        "description": text,
    }]


def optimize_v2(request: OptimizationRequestV2) -> dict:
    if request.resource.category in NOT_PLANNED_CATEGORIES:
        raise ContractError("Reusable medical equipment is not planned by the ML component.")

    policy = request.planning_policy
    if policy is None:
        return _envelope(request, [], [], [
            "No complete planning policy (criticality, minimum stock, coverage, lead time): no plan."
        ])

    forecast = request.forecast
    calibration = forecast.calibration
    lead_time = request.inventory.lead_time_days
    as_of = request.as_of_date
    forecast_date = as_of + timedelta(days=1)
    if not forecast.daily_forecast:
        raise ContractError("forecast.daily_forecast is required in 2.0.")
    if calibration is None:
        raise ContractError("forecast.calibration is required when a planning policy is sent.")
    if lead_time is None:
        raise ContractError("inventory.lead_time_days (the planning lead time) is required.")
    if forecast.forecast_date != forecast_date:
        raise ContractError(f"forecast_date {forecast.forecast_date} is not the day after as_of_date {as_of}.")
    if (calibration.lead_time_days, calibration.criticality, calibration.minimum_required_stock) != (
            lead_time, policy.criticality, policy.minimum_required_stock):
        raise ContractError("The forecast's calibration is for another planning policy than the one sent.")

    warnings: list[str] = []
    deliveries = _arriving(request.inventory.expected_deliveries, as_of, warnings, "")
    batches = _batches(request.batches)

    donors, skipped = [], []
    for other in request.other_locations:
        if other.location_id == request.location.location_id:
            continue
        if other.daily_forecast is None or other.safety_stock is None or other.expected_deliveries is None:
            skipped.append({"location_id": other.location_id, "reason": "No forecast at the cutoff."})
            continue
        if other.forecast_date != forecast_date:
            skipped.append({"location_id": other.location_id, "reason": "Forecast from another cutoff."})
            continue
        donors.append({
            "location_id": other.location_id,
            "available_stock": other.available_stock,
            "daily_forecast": other.daily_forecast,
            "safety_stock": other.safety_stock,
            "batches": _batches(other.batches),
            "expected_deliveries": _arriving(
                other.expected_deliveries, as_of, warnings, f"at location {other.location_id} "),
        })

    safety_stock = calibration.safety_stock
    common = dict(
        as_of_date=as_of.isoformat(),
        available_stock=request.inventory.available_stock,
        daily_forecast=forecast.daily_forecast,
        safety_stock=safety_stock,
        batches=batches,
        expected_deliveries=deliveries,
    )
    try:
        plan = plan_with_forecasts(
            resource_id=request.resource.resource_id,
            destination_location_id=request.location.location_id,
            lead_time_days=lead_time,
            coverage_days=policy.coverage_days,
            donors=donors,
            tracks_expiry=policy.tracks_expiry,
            limited_data=calibration.safety_stock_details.limited_data,
            earliest_order_date=forecast_date.isoformat(),
            **common,
        )
    except RuntimeError as error:  # "No feasible procurement quantity found."
        try:
            initial = _risk(simulate_inventory(**common))
        except ValueError as invalid:
            raise ContractError(str(invalid)) from invalid
        warnings.append(f"No feasible plan: {error} Urgent human review.")
        return _envelope(request, [], _shortage_alert(request, initial, None, policy.criticality), warnings,
                         initial_risk=initial, final_risk=None, skipped_locations=skipped,
                         reorder_point=calibration.reorder_point)
    except ValueError as error:
        raise ContractError(str(error)) from error

    initial, final = _risk(plan["initial_risk"]), _risk(plan["final_risk"])
    procurement = plan["procurement"]
    safety_int = int(round(safety_stock))

    recommendations = []
    for rec in plan["recommendations"]:
        if rec["recommendation_type"] == "TRANSFER":
            moved = [
                {"batch_id": b["batch_id"], "quantity": int(round(b["available_quantity"]))}
                for b in rec["batches"] if b.get("batch_id") is not None and round(b["available_quantity"]) > 0
            ]
            recommendations.append({
                "recommendation_type": "TRANSFER",
                "resource_id": rec["resource_id"],
                "destination_location_id": rec["destination_location_id"],
                "source_location_id": rec["source_location_id"],
                "supplier_id": None,
                "suggested_quantity": int(rec["suggested_quantity"]),
                "safety_stock": safety_int,
                "order_by": forecast_date.isoformat(),
                "reason": (f"{rec['reason']} The donor keeps its own forecast need and safety stock."
                           if rec["donor_remains_safe"] else rec["reason"]),
                "expected_impact": {"batches": moved, "donor_remains_safe": bool(rec["donor_remains_safe"])},
            })
        else:
            recommendations.append({
                "recommendation_type": "PURCHASE",
                "resource_id": rec["resource_id"],
                "destination_location_id": rec["destination_location_id"],
                "source_location_id": None,
                "supplier_id": None,
                "suggested_quantity": int(rec["suggested_quantity"]),
                "safety_stock": safety_int,
                "order_by": procurement["recommended_order_date"],
                "reason": (f"{rec['reason']} First risk on {procurement['first_risk_date']}; with the planning lead "
                           f"time of {lead_time} days an order on {procurement['recommended_order_date']} arrives "
                           f"by {procurement['expected_arrival']} and covers until "
                           f"{procurement['coverage_end_date']}."),
                "expected_impact": {
                    "arrives_by": procurement["expected_arrival"],
                    "planning_lead_time_days": lead_time,
                    "coverage_end_date": procurement["coverage_end_date"],
                    "coverage_truncated": procurement["coverage_truncated"],
                    "urgent": procurement["urgent"],
                },
            })

    urgent = bool(procurement.get("urgent")) or procurement["action"] == "URGENT_REVIEW"
    covered_until = procurement.get("coverage_end_date")
    for w in plan["warnings"]:
        warnings.append(f"URGENT_REVIEW: {w}" if w.startswith("Regular procurement may arrive too late") else w)
    if final["stockout_date"] is not None and covered_until and final["stockout_date"] > covered_until:
        warnings.append(f"The remaining shortage risk from {final['stockout_date']} is after the period this order "
                        f"covers (until {covered_until}); the next daily run plans it.")
    if initial["stockout_date"] is None and initial["below_safety_date"] is not None:
        warnings.append(f"Without action stock falls below the safety stock ({safety_int}) on "
                        f"{initial['below_safety_date']}, without a shortage.")
    if not recommendations and initial["stockout_date"] is None and initial["below_safety_date"] is None:
        warnings.append("No action needed: no shortage or safety stock risk within the forecast horizon.")

    return _envelope(
        request, recommendations,
        _shortage_alert(request, initial, final, policy.criticality, urgent, covered_until, procurement), warnings,
        initial_risk=initial, final_risk=final, expected_impact=plan["expected_impact"],
        skipped_locations=skipped + plan["skipped_locations"], reorder_point=calibration.reorder_point,
    )
