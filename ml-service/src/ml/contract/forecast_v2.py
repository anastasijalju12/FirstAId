"""POST /ml/forecast, contract 2.0.

With a complete planning policy (and its lead time in inventory.lead_time_days) the forecast is calibrated by
decision_engine.calibration.calibrate_resource: rolling backtests, adaptive bias correction and the safety stock for
the policy. Without one it is the plain Chronos forecast with calibration null and a warning. Either way the daily
series covers 30 days from forecast_date = as_of_date + 1, and each horizon total is the sum of its days. Cumulative
bounds stay null (daily quantiles do not add up to cumulative ones)."""

from datetime import datetime, timedelta, timezone

from contract.errors import ContractError
from contract.schemas_v2 import ForecastRequestV2
from decision_engine.calibration import calibrate_resource
from forecasting import chronos_model

SCHEMA_V2 = "2.0"
FORECAST_DAYS = 30  # the decision engine plans over 30 days
MAX_WINDOWS = 30
MODEL = {"name": "amazon/chronos-bolt-tiny", "version": "2.0", "is_simulated": False}


def validate_history(observations, horizons, as_of_date=None):
    """Same rules as 1.0, plus (2.0) the series must end on the cutoff."""
    if len(observations) < 28:
        raise ContractError("At least 28 daily observations required.")
    for previous, current in zip(observations, observations[1:]):
        if current.date - previous.date != timedelta(days=1):
            raise ContractError("Observations must be consecutive daily records.")
    if any(h <= 0 or h > 30 for h in horizons):
        raise ContractError("Forecast horizons must be between 1 and 30 days.")
    if len(set(horizons)) != len(horizons):
        raise ContractError("Forecast horizons must be unique.")
    if as_of_date is not None and observations[-1].date != as_of_date:
        raise ContractError(
            f"History must end on as_of_date {as_of_date}; it ends on {observations[-1].date}."
        )


def forecast_v2(request: ForecastRequestV2) -> dict:
    observations = request.historical_observations
    validate_history(observations, request.forecast_horizons, request.as_of_date)
    history = [o.quantity for o in observations]

    policy = request.planning_policy
    lead_time = request.inventory.lead_time_days if request.inventory else None
    warnings: list[str] = []
    calibration = None

    try:
        if policy is not None and lead_time is not None:
            result = calibrate_resource(
                history=history,
                lead_time_days=lead_time,
                minimum_required_stock=policy.minimum_required_stock,
                criticality=policy.criticality,
                forecast_horizon=FORECAST_DAYS,
                max_windows=MAX_WINDOWS,
            )
            daily = [float(q) for q in result["daily_forecast"]]
            raw = [float(q) for q in result["raw_forecast"]]
            details = result["safety_stock_details"]
            calibration = {
                "alpha": float(result["alpha"]),
                "historical_bias": float(result["historical_bias"]),
                "backtesting_windows": int(result["backtesting_windows"]),
                "lead_time_days": int(result["lead_time_days"]),
                "criticality": result["criticality"],
                "minimum_required_stock": policy.minimum_required_stock,
                "safety_stock": float(result["safety_stock"]),
                "reorder_point": float(result["reorder_point"]),
                "safety_stock_details": {
                    "safety_stock": float(details["safety_stock"]),
                    "statistical_stock": (
                        float(details["statistical_stock"]) if details["statistical_stock"] is not None else None
                    ),
                    "service_level": float(details["service_level"]),
                    "sample_size": int(details["sample_size"]),
                    "method": details["method"],
                    "limited_data": bool(details["limited_data"]),
                },
            }
            if details["method"] == "INSTITUTIONAL_MINIMUM":
                warnings.append(
                    f"limited_data: only {details['sample_size']} backtest errors; the safety stock is the "
                    f"institutional minimum ({policy.minimum_required_stock:g})."
                )
            elif details["limited_data"]:
                warnings.append(
                    f"limited_data: {details['sample_size']} calibration samples; a "
                    f"{details['service_level']:.1%} service level is not proven by them."
                )
        else:
            prediction = chronos_model.predict_demand(history, prediction_length=FORECAST_DAYS)
            daily = raw = [float(q) for q in prediction["forecast"]]
            missing = "planning policy" if policy is None else "planning lead time"
            warnings.append(f"No {missing}: forecast only, no calibration or safety stock.")
    except ValueError as error:
        raise ContractError(str(error)) from error

    points = [
        {
            "horizon_days": h,
            "predicted_quantity": round(sum(daily[:h]), 2),
            "lower_bound": None,
            "upper_bound": None,
        }
        for h in sorted(request.forecast_horizons)
    ]
    return {
        "schema_version": SCHEMA_V2,
        "request_id": request.request_id,
        "series": {
            "resource_id": request.series.resource_id,
            "category_code": request.series.category_code,
            "aggregation_level": request.series.aggregation_level,
        },
        "forecast": points,
        "model": MODEL,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "metadata": {
            "forecast_date": (request.as_of_date + timedelta(days=1)).isoformat(),
            "daily_forecast": daily,
            "raw_daily_forecast": raw,
            "calibration": calibration,
            "warnings": warnings,
        },
    }
