import numpy as np

from evaluation.backtesting import (
    backtest,
    calculate_metrics
)

from adaptive.forecast_correction import (
    select_alpha,
    correct_forecast,
    calculate_bias
)


# Isti sinteticki podaci kao ranije
rng = np.random.default_rng(42)

days = np.arange(300)

history = np.maximum(
    0,
    15
    + 0.04 * days
    + 3 * np.sin(2 * np.pi * days / 7)
    + rng.normal(0, 1.5, len(days))
).round()


# 1. Razvojni skup - prvih 240 dana
development_results = backtest(history[:240])


# 2. Izbor intenziteta korekcije
best_alpha, scores = select_alpha(
    development_results
)

print("Alpha scores:", scores)
print("Best alpha:", best_alpha)


# 3. Greske dostupne pre finalnog testa
historical_errors = np.concatenate([
    result["chronos_errors"]
    for result in development_results
])

print(
    "Historical bias:",
    calculate_bias(historical_errors)
)


# 4. Finalni test - poslednjih 60 dana
test_results = backtest(
    history,
    initial_history=240,
    horizon=30
)


# 5. Adaptivna korekcija
for result in test_results:

    result["adaptive"] = correct_forecast(
        result["chronos"],
        historical_errors,
        best_alpha
    )


# 6. Poredjenje sva tri pristupa
for model in ["baseline", "chronos", "adaptive"]:

    print(f"\nMODEL: {model.upper()}")

    actual = np.concatenate([
        result["actual"]
        for result in test_results
    ])

    predicted = np.concatenate([
        result[model]
        for result in test_results
    ])

    print(
        "Daily:",
        calculate_metrics(actual, predicted)
    )

    for horizon in [7, 14, 30]:

        actual_totals = [
            result["actual"][:horizon].sum()
            for result in test_results
        ]

        predicted_totals = [
            result[model][:horizon].sum()
            for result in test_results
        ]

        print(
            f"{horizon} days:",
            calculate_metrics(
                actual_totals,
                predicted_totals
            )
        )
