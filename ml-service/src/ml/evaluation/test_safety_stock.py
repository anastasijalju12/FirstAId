import numpy as np

from evaluation.backtesting import backtest

from adaptive.forecast_correction import (
    correct_forecast
)

from adaptive.safety_stock import (
    calculate_safety_stock,
    calculate_reorder_point
)

from forecasting.chronos_model import predict_demand


# Isti sinteticki podaci
rng = np.random.default_rng(42)

days = np.arange(300)

history = np.maximum(
    0,
    15
    + 0.04 * days
    + 3 * np.sin(2 * np.pi * days / 7)
    + rng.normal(0, 1.5, len(days))
).round()


lead_time = 4

# Alpha iz prethodne razvojne evaluacije
alpha = 1.0


# 1. Razvojni backtesting za vreme nabavke
results = backtest(
    history[:240],
    initial_history=120,
    horizon=lead_time
)


# 2. Prikupljanje kumulativnih gresaka
historical_errors = []
lead_time_errors = []

for result in results:

    if len(historical_errors) >= 12:

        corrected = correct_forecast(
            result["chronos"],
            historical_errors,
            alpha
        )

        cumulative_error = (
            result["actual"].sum()
            - corrected.sum()
        )

        lead_time_errors.append(
            cumulative_error
        )

    # Dodajemo greske tek nakon predikcije
    historical_errors.extend(
        result["chronos_errors"].tolist()
    )


print("Lead-time error samples:", len(lead_time_errors))

print(
    "Mean cumulative error:",
    np.mean(lead_time_errors)
)


# 3. Predikcija na kraju razvojnog perioda
forecast = predict_demand(
    history[:240],
    prediction_length=30
)["forecast"]


forecast = correct_forecast(
    forecast,
    historical_errors,
    alpha
)


# 4. Test razlicitih nivoa kriticnosti
for criticality in [
    "LOW",
    "MEDIUM",
    "HIGH",
    "CRITICAL"
]:

    result = calculate_safety_stock(
        historical_errors=lead_time_errors,
        minimum_required_stock=5,
        criticality=criticality
    )

    reorder_point = calculate_reorder_point(
        daily_forecast=forecast,
        lead_time_days=lead_time,
        safety_stock=result["safety_stock"]
    )

    print(f"\nCRITICALITY: {criticality}")

    print(result)

    print(
        "Expected demand during lead time:",
        round(sum(forecast[:lead_time]), 2)
    )

    print("Reorder point:", reorder_point)
