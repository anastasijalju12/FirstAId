import math
from datetime import timedelta

from risk.inventory_risk import (
    simulate_inventory,
    parse_date,
    validate_quantity
)


def optimize_procurement(
    as_of_date,
    available_stock,
    daily_forecast,
    safety_stock,
    lead_time_days,
    batches=None,
    expected_deliveries=None,
    coverage_days=7,
    earliest_order_date=None
):

    as_of_date = parse_date(as_of_date)

    # Najraniji dan kada narudzbina moze da se posalje.
    # Podrazumevano as_of_date (kao ranije). Backend planira posle
    # zavrsenog dana as_of_date, pa salje as_of_date + 1.
    earliest_order_date = (
        parse_date(earliest_order_date)
        if earliest_order_date is not None
        else as_of_date
    )

    daily_forecast = [
        validate_quantity(q)
        for q in daily_forecast
    ]

    safety_stock = validate_quantity(safety_stock)

    if not daily_forecast:
        raise ValueError("Forecast cannot be empty.")

    if (
        not isinstance(lead_time_days, int)
        or lead_time_days <= 0
    ):
        raise ValueError("Invalid lead time.")

    if (
        not isinstance(coverage_days, int)
        or coverage_days <= 0
    ):
        raise ValueError("Invalid coverage period.")

    expected_deliveries = expected_deliveries or []

    # Pomocna funkcija za simulaciju
    def run_simulation(deliveries):

        return simulate_inventory(
            as_of_date=as_of_date,
            available_stock=available_stock,
            daily_forecast=daily_forecast,
            safety_stock=safety_stock,
            batches=batches,
            expected_deliveries=deliveries
        )

    # 1. Simulacija bez dodatne nabavke
    baseline = run_simulation(expected_deliveries)

    risk_dates = [
        parse_date(value)
        for value in [
            baseline["first_below_safety_date"],
            baseline["first_shortage_date"]
        ]
        if value is not None
    ]

    # 2. Ako nema rizika, nema potrebe za nabavkom
    if not risk_dates:

        return {
            "action": "NO_ACTION",
            "suggested_quantity": 0,
            "reason": "No shortage or safety stock risk.",
            "baseline": baseline
        }

    first_risk_date = min(risk_dates)

    # 3. Odredjivanje datuma narucivanja
    order_by = first_risk_date - timedelta(
        days=lead_time_days
    )

    order_date = max(
        earliest_order_date,
        order_by
    )

    arrival_date = order_date + timedelta(
        days=lead_time_days
    )

    # Da li redovna nabavka stize dovoljno rano?
    urgent = arrival_date > first_risk_date

    arrival_index = (
        arrival_date - as_of_date
    ).days - 1

    # Ako isporuka stize van horizonta predikcije
    if arrival_index >= len(daily_forecast):

        return {
            "action": "URGENT_REVIEW",
            "suggested_quantity": None,
            "order_by": order_by.isoformat(),
            "expected_arrival": arrival_date.isoformat(),
            "urgent": True,
            "reason": (
                "Regular procurement arrives "
                "outside the forecast horizon."
            ),
            "baseline": baseline
        }

    # 4. Period koji nova nabavka treba da pokrije
    end_index = min(
        arrival_index + coverage_days,
        len(daily_forecast)
    )

    coverage_end_date = (
        as_of_date + timedelta(days=end_index)
    )

    coverage_truncated = (
        end_index - arrival_index < coverage_days
    )

    # 5. Simulacija sa dodatnom nabavkom
    def simulate_purchase(quantity):

        deliveries = list(expected_deliveries)

        if quantity > 0:

            deliveries.append({
                "expected_date":
                    arrival_date.isoformat(),
                "quantity": quantity
            })

        return run_simulation(deliveries)

    # 6. Provera da li je kolicina dovoljna
    def is_feasible(result):

        protected_period = result["timeline"][
            arrival_index:end_index
        ]

        return all(
            not day["below_safety_stock"]
            and day["unmet_demand"] == 0
            for day in protected_period
        )

    # 7. Gornja granica potrebne kolicine
    low = 0

    high = math.ceil(
        sum(
            daily_forecast[
                arrival_index:end_index
            ]
        ) + safety_stock
    )

    # 8. Binarna pretraga minimalne kolicine
    iterations = 0

    while low < high:

        middle = (low + high) // 2

        simulation = simulate_purchase(middle)

        iterations += 1

        if is_feasible(simulation):

            high = middle

        else:

            low = middle + 1

    suggested_quantity = low

    # 9. Konacna simulacija
    optimized = simulate_purchase(
        suggested_quantity
    )

    if not is_feasible(optimized):
        raise RuntimeError(
            "No feasible procurement quantity found."
        )

    # 10. Poredjenje scenarija
    unmet_reduction = round(
        baseline["total_unmet_demand"]
        - optimized["total_unmet_demand"],
        2
    )

    expired_reduction = round(
        baseline["total_expired_quantity"]
        - optimized["total_expired_quantity"],
        2
    )

    unmet_before_arrival = round(
        sum(
            day["unmet_demand"]
            for day in baseline["timeline"][
                :arrival_index
            ]
        ),
        2
    )

    if suggested_quantity == 0:

        action = (
            "URGENT_REVIEW"
            if urgent else "NO_ACTION"
        )

    else:

        action = "PURCHASE"

    return {
        "action": action,

        "suggested_quantity": suggested_quantity,

        "first_risk_date":
            first_risk_date.isoformat(),

        "order_by": order_by.isoformat(),

        "recommended_order_date":
            order_date.isoformat(),

        "expected_arrival":
            arrival_date.isoformat(),

        "coverage_end_date":
            coverage_end_date.isoformat(),

        "coverage_days": end_index - arrival_index,

        "coverage_truncated": coverage_truncated,

        "lead_time_days": lead_time_days,

        "safety_stock": safety_stock,

        "urgent": urgent,

        "optimization_method": "BINARY_SEARCH",

        "iterations": iterations,

        "expected_impact": {

            "unmet_demand_reduction":
                unmet_reduction,

            "expired_quantity_reduction":
                expired_reduction,

            "unmet_demand_before_arrival":
                unmet_before_arrival,

            "baseline_shortage_date":
                baseline["first_shortage_date"],

            "optimized_shortage_date":
                optimized["first_shortage_date"]
        },

        "baseline": baseline,

        "optimized": optimized
    }
