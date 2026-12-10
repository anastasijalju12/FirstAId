import numpy as np

from forecasting.chronos_model import predict_demand


# Referentni statisticki model
def moving_average(history, horizon, window=7):

    average = np.mean(history[-window:])

    return np.full(horizon, average)


# Metrike evaluacije
def calculate_metrics(actual, predicted):

    actual = np.asarray(actual, dtype=float)
    predicted = np.asarray(predicted, dtype=float)

    errors = actual - predicted

    total = np.sum(np.abs(actual))

    return {
        "MAE": round(float(np.mean(np.abs(errors))), 3),

        "RMSE": round(
            float(np.sqrt(np.mean(errors ** 2))), 3
        ),

        "WAPE": round(
            float(np.sum(np.abs(errors)) / total * 100), 3
        ) if total > 0 else None,

        "Bias": round(float(np.mean(errors)), 3)
    }


# Rolling backtesting
def backtest(history, initial_history=120, horizon=30):

    results = []

    for split in range(
        initial_history,
        len(history) - horizon + 1,
        horizon
    ):

        context = history[:split]

        actual = history[split:split + horizon]

        # Chronos predikcija
        chronos = np.array(
            predict_demand(context, horizon)["forecast"]
        )

        # Baseline predikcija
        baseline = moving_average(context, horizon)

        results.append({
            "split": split,
            "actual": actual,
            "chronos": chronos,
            "baseline": baseline,
            "chronos_errors": actual - chronos
        })

    return results


def evaluate(results):

    for model in ["baseline", "chronos"]:

        print(f"\nMODEL: {model.upper()}")

        # Evaluacija dnevnih predikcija
        actual = np.concatenate([
            result["actual"]
            for result in results
        ])

        predicted = np.concatenate([
            result[model]
            for result in results
        ])

        print("Daily:", calculate_metrics(actual, predicted))

        # Evaluacija kumulativnih predikcija
        for horizon in [7, 14, 30]:

            actual_totals = [
                result["actual"][:horizon].sum()
                for result in results
            ]

            predicted_totals = [
                result[model][:horizon].sum()
                for result in results
            ]

            print(
                f"{horizon} days:",
                calculate_metrics(
                    actual_totals,
                    predicted_totals
                )
            )


if __name__ == "__main__":

    # Privremeni sinteticki podaci
    rng = np.random.default_rng(42)

    days = np.arange(300)

    history = np.maximum(
        0,
        15
        + 0.04 * days
        + 3 * np.sin(2 * np.pi * days / 7)
        + rng.normal(0, 1.5, len(days))
    ).round()

    # Poslednjih 60 dana ne koristimo jos
    development = history[:240]

    results = backtest(development)

    print("Number of backtesting windows:", len(results))

    evaluate(results)
