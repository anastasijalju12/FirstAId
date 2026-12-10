import numpy as np


def calculate_bias(errors):

    errors = np.asarray(errors, dtype=float)

    if len(errors) == 0:
        return 0.0

    return float(np.mean(errors))


def correct_forecast(forecast, historical_errors, alpha=0.5):

    if not 0 <= alpha <= 1:
        raise ValueError("Alpha must be between 0 and 1.")

    forecast = np.asarray(forecast, dtype=float)

    bias = calculate_bias(historical_errors)

    corrected = forecast + alpha * bias

    return np.maximum(0, corrected)


def select_alpha(results):

    candidates = [0.0, 0.25, 0.5, 0.75, 1.0]

    scores = {}

    for alpha in candidates:

        historical_errors = []
        validation_errors = []

        for result in results:

            # Koristimo iskljucivo greske
            # iz prethodnih vremenskih prozora

            if historical_errors:

                corrected = correct_forecast(
                    result["chronos"],
                    historical_errors,
                    alpha
                )

                error = abs(
                    result["actual"].sum()
                    - corrected.sum()
                )

                validation_errors.append(error)

            # Tek nakon evaluacije dodajemo
            # greske trenutnog prozora
            historical_errors.extend(
                result["chronos_errors"].tolist()
            )

        scores[alpha] = (
            float(np.mean(validation_errors))
            if validation_errors
            else float("inf")
        )

    best_alpha = min(scores, key=scores.get)

    return best_alpha, scores
