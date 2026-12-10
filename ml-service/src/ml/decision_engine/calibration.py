import numpy as np

from forecasting.chronos_model import predict_demand

from adaptive.forecast_correction import (
    select_alpha,
    correct_forecast,
    calculate_bias
)

from adaptive.safety_stock import (
    calculate_safety_stock,
    calculate_reorder_point
)


def calibrate_resource(
    history,
    lead_time_days,
    minimum_required_stock,
    criticality="MEDIUM",
    forecast_horizon=30,
    max_windows=30
):

    history = np.asarray(history, dtype=float)

    if history.ndim != 1 or len(history) < 28:
        raise ValueError("Insufficient historical data.")

    if not np.all(np.isfinite(history)):
        raise ValueError("Invalid historical data.")

    if np.any(history < 0):
        raise ValueError("Negative consumption.")

    if not 1 <= lead_time_days <= forecast_horizon <= 30:
        raise ValueError("Invalid forecast or lead time.")

    if max_windows < 1:
        raise ValueError("Invalid number of windows.")

    results = []

    # 1. Rolling backtesting
    splits = list(range(
        28,
        len(history) - lead_time_days + 1,
        lead_time_days
    ))

    # Ogranicavamo broj poziva modela
    splits = splits[-max_windows:]

    for split in splits:

        prediction = predict_demand(
            history[:split],
            prediction_length=forecast_horizon
        )

        predicted = np.asarray(
            prediction["forecast"][:lead_time_days]
        )

        actual = history[
            split:split + lead_time_days
        ]

        results.append({
            "actual": actual,
            "chronos": predicted,
            "chronos_errors": actual - predicted
        })

    # 2. Odvojeni skupovi za izbor alpha i rezervu
    tuning_count = len(results) // 2

    tuning_results = results[:tuning_count]
    calibration_results = results[tuning_count:]

    # 3. Automatski izbor alpha
    if len(tuning_results) >= 4:

        alpha, _ = select_alpha(
            tuning_results
        )

    else:

        alpha = 0.0

    historical_errors = []

    for result in tuning_results:

        historical_errors.extend(
            result["chronos_errors"].tolist()
        )

    # 4. Kalibracija sigurnosne zalihe
    lead_time_errors = []

    for result in calibration_results:

        corrected = correct_forecast(
            result["chronos"],
            historical_errors,
            alpha
        )

        cumulative_error = float(
            result["actual"].sum()
            - corrected.sum()
        )

        lead_time_errors.append(
            cumulative_error
        )

        historical_errors.extend(
            result["chronos_errors"].tolist()
        )

    # 5. Predikcija buduce potrosnje
    prediction = predict_demand(
        history,
        prediction_length=forecast_horizon
    )

    raw_forecast = prediction["forecast"]

    adaptive_forecast = correct_forecast(
        raw_forecast,
        historical_errors,
        alpha
    ).tolist()

    # 6. Dinamicka sigurnosna zaliha
    safety = calculate_safety_stock(
        historical_errors=lead_time_errors,
        minimum_required_stock=minimum_required_stock,
        criticality=criticality
    )

    # 7. Reorder point
    reorder_point = calculate_reorder_point(
        daily_forecast=adaptive_forecast,
        lead_time_days=lead_time_days,
        safety_stock=safety["safety_stock"]
    )

    return {

        "raw_forecast": raw_forecast,

        "daily_forecast": adaptive_forecast,

        "alpha": float(alpha),

        "historical_bias": calculate_bias(
            historical_errors
        ),

        "backtesting_windows": len(results),

        "safety_stock": safety["safety_stock"],

        "safety_stock_details": safety,

        "reorder_point": reorder_point,

        "criticality": criticality,

        "lead_time_days": lead_time_days
    }
