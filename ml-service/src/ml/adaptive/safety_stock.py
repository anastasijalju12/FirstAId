import math
import numpy as np


SERVICE_LEVELS = {
    "LOW": 0.90,
    "MEDIUM": 0.95,
    "HIGH": 0.99,
    "CRITICAL": 0.999
}


def calculate_safety_stock(
    historical_errors,
    minimum_required_stock,
    criticality="MEDIUM"
):

    if criticality not in SERVICE_LEVELS:
        raise ValueError("Invalid resource criticality.")

    if minimum_required_stock < 0:
        raise ValueError("Minimum stock cannot be negative.")

    errors = np.asarray(
        historical_errors,
        dtype=float
    )

    if not np.all(np.isfinite(errors)):
        raise ValueError("Invalid historical errors.")

    service_level = SERVICE_LEVELS[criticality]

    # Ako nema dovoljno istorijskih gresaka,
    # koristimo institucionalnu rezervu.
    if len(errors) < 10:

        return {
            "safety_stock": math.ceil(
                minimum_required_stock
            ),
            "statistical_stock": None,
            "service_level": service_level,
            "sample_size": len(errors),
            "method": "INSTITUTIONAL_MINIMUM",
            "limited_data": True
        }

    # Empirijski kvantil kumulativnih gresaka
    statistical_stock = max(
        0,
        float(
            np.quantile(
                errors,
                service_level,
                method="higher"
            )
        )
    )

    safety_stock = math.ceil(
        max(
            statistical_stock,
            minimum_required_stock
        )
    )

    return {
        "safety_stock": safety_stock,
        "statistical_stock": math.ceil(
            statistical_stock
        ),
        "service_level": service_level,
        "sample_size": len(errors),
        "method": "EMPIRICAL_ERROR_QUANTILE",
        "limited_data": (
            len(errors) * (1 - service_level) < 5
        )
    }


def calculate_reorder_point(
    daily_forecast,
    lead_time_days,
    safety_stock
):

    if lead_time_days <= 0:
        raise ValueError("Invalid lead time.")

    if len(daily_forecast) < lead_time_days:
        raise ValueError("Insufficient forecast horizon.")

    expected_demand = sum(
        daily_forecast[:lead_time_days]
    )

    return math.ceil(
        expected_demand + safety_stock
    )
