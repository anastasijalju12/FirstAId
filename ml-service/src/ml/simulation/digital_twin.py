import math
import json
import numpy as np

from datetime import date, timedelta
from time import perf_counter

from decision_engine.calibration import (
    calibrate_resource
)

from optimization.procurement import (
    optimize_procurement
)


# Parametri simulacije

HISTORY_DAYS = 300
SIMULATION_DAYS = 60

LEAD_TIME = 4
COVERAGE_DAYS = 7

MINIMUM_STOCK = 10
FORECAST_HORIZON = 30

UPDATE_INTERVAL = 7
SHELF_LIFE = 21

START_DATE = date(2026, 12, 10)


# 1. Generisanje sinteticke potrosnje

def generate_demand():

    rng = np.random.default_rng(2026)

    days = np.arange(
        HISTORY_DAYS + SIMULATION_DAYS
    )

    trend = 12 + 0.025 * days

    seasonal = 3 * np.sin(
        2 * np.pi * days / 7
    )

    noise = rng.normal(
        0, 2, len(days)
    )

    demand = trend + seasonal + noise

    # Iznenadno povecanje potraznje
    demand[320:335] += 6

    return np.maximum(
        0, demand
    ).round().tolist()


# 2. Priprema ML predikcija
# Koristimo samo istoriju dostupnu u tom trenutku.

def prepare_forecasts(demand):

    forecasts = {}

    for offset in range(
        0,
        SIMULATION_DAYS,
        UPDATE_INTERVAL
    ):

        history = demand[
            :HISTORY_DAYS + offset
        ]

        calibration = calibrate_resource(
            history=history,

            lead_time_days=LEAD_TIME,

            minimum_required_stock=MINIMUM_STOCK,

            criticality="HIGH",

            forecast_horizon=FORECAST_HORIZON,

            max_windows=20
        )

        forecasts[offset] = calibration

        print(
            f"Calibration day {offset + 1}: "
            f"alpha={calibration['alpha']}, "
            f"safety={calibration['safety_stock']}"
        )

    return forecasts


# 3. Simulacija jedne strategije

def simulate_strategy(
    strategy,
    demand,
    forecasts
):

    # Iste pocetne zalihe za sve strategije

    batches = [
        {
            "available_quantity": 45.0,
            "expiry_date": (
                START_DATE + timedelta(days=1)
            ).isoformat()
        },
        {
            "available_quantity": 100.0,
            "expiry_date": (
                START_DATE + timedelta(days=35)
            ).isoformat()
        }
    ]

    initial_stock = sum(
        batch["available_quantity"]
        for batch in batches
    )

    pending_orders = []

    total_demand = 0.0
    total_fulfilled = 0.0
    total_unmet = 0.0
    total_expired = 0.0
    total_ordered = 0
    total_received = 0

    stockout_days = 0
    number_of_orders = 0

    timeline = []

    # Fiksna pravila tradicionalne strategije

    initial_history = demand[:HISTORY_DAYS]

    average_demand = np.mean(
        initial_history[-28:]
    )

    fixed_reorder_point = math.ceil(
        average_demand * LEAD_TIME
        + MINIMUM_STOCK
    )

    fixed_target_stock = math.ceil(
        average_demand
        * (LEAD_TIME + COVERAGE_DAYS)
        + MINIMUM_STOCK
    )

    # 4. Simulacija rada ustanove

    for offset in range(SIMULATION_DAYS):

        current_date = (
            START_DATE + timedelta(days=offset)
        )

        as_of_date = (
            current_date - timedelta(days=1)
        )

        current_stock = sum(
            batch["available_quantity"]
            for batch in batches
        )

        quantity_to_order = 0

        safety_stock = MINIMUM_STOCK

        # STRATEGIJA A
        # Tradicionalno upravljanje zalihama

        if strategy == "TRADITIONAL":

            inventory_position = (
                current_stock
                + sum(
                    order["quantity"]
                    for order in pending_orders
                )
            )

            if inventory_position <= fixed_reorder_point:

                quantity_to_order = math.ceil(
                    max(
                        0,
                        fixed_target_stock
                        - inventory_position
                    )
                )

        # STRATEGIJE B i C
        # Nabavka zasnovana na ML predikcijama

        else:

            forecast_start = (
                offset // UPDATE_INTERVAL
            ) * UPDATE_INTERVAL

            calibration = forecasts[forecast_start]

            forecast_offset = (
                offset - forecast_start
            )

            if strategy == "CHRONOS":

                daily_forecast = calibration[
                    "raw_forecast"
                ][forecast_offset:]

            elif strategy == "MEDISIGHT":

                daily_forecast = calibration[
                    "daily_forecast"
                ][forecast_offset:]

                safety_stock = calibration[
                    "safety_stock"
                ]

            else:

                raise ValueError(
                    "Unknown strategy."
                )

            recommendation = optimize_procurement(

                as_of_date=as_of_date,

                available_stock=current_stock,

                daily_forecast=daily_forecast,

                safety_stock=safety_stock,

                lead_time_days=LEAD_TIME,

                batches=batches,

                expected_deliveries=pending_orders,

                coverage_days=COVERAGE_DAYS
            )

            # Narucujemo samo ako je danas
            # preporuceni trenutak nabavke.

            if recommendation["action"] == "PURCHASE":

                order_date = date.fromisoformat(
                    recommendation[
                        "recommended_order_date"
                    ]
                )

                if order_date <= as_of_date:

                    quantity_to_order = recommendation[
                        "suggested_quantity"
                    ]

        # 5. Kreiranje simulirane narudzbine

        if quantity_to_order > 0:

            arrival_date = (
                as_of_date
                + timedelta(days=LEAD_TIME)
            )

            pending_orders.append({

                "expected_date":
                    arrival_date.isoformat(),

                "quantity":
                    quantity_to_order
            })

            total_ordered += quantity_to_order

            number_of_orders += 1

        # 6. Istek rokova trajanja

        expired_today = 0.0

        active_batches = []

        for batch in batches:

            expiry = date.fromisoformat(
                batch["expiry_date"]
            )

            # Datum isteka = poslednji upotrebljivi dan
            if expiry < current_date:

                expired_today += batch[
                    "available_quantity"
                ]

            else:

                active_batches.append(batch)

        batches = active_batches

        total_expired += expired_today

        # 7. Prijem isporuka

        remaining_orders = []

        received_today = 0

        for order in pending_orders:

            delivery_date = date.fromisoformat(
                order["expected_date"]
            )

            if delivery_date == current_date:

                quantity = order["quantity"]

                batches.append({

                    "available_quantity":
                        float(quantity),

                    "expiry_date": (
                        current_date
                        + timedelta(days=SHELF_LIFE)
                    ).isoformat()
                })

                received_today += quantity

            else:

                remaining_orders.append(order)

        pending_orders = remaining_orders

        total_received += received_today

        # 8. Realizacija stvarne potraznje
        # Ovaj podatak nije koriscen pri odluci.

        actual_demand = demand[
            HISTORY_DAYS + offset
        ]

        remaining_demand = actual_demand

        # FEFO

        batches.sort(
            key=lambda batch: batch["expiry_date"]
        )

        for batch in batches:

            consumed = min(
                batch["available_quantity"],
                remaining_demand
            )

            batch["available_quantity"] -= consumed

            remaining_demand -= consumed

            if remaining_demand <= 1e-9:

                remaining_demand = 0.0

                break

        batches = [
            batch for batch in batches
            if batch["available_quantity"] > 1e-9
        ]

        # 9. Evidentiranje rezultata

        fulfilled = (
            actual_demand - remaining_demand
        )

        total_demand += actual_demand

        total_fulfilled += fulfilled

        total_unmet += remaining_demand

        if remaining_demand > 1e-9:

            stockout_days += 1

        remaining_stock = sum(
            batch["available_quantity"]
            for batch in batches
        )

        timeline.append({

            "date": current_date.isoformat(),

            "actual_demand": actual_demand,

            "remaining_stock":
                round(remaining_stock, 2),

            "safety_stock": safety_stock,

            "ordered": quantity_to_order,

            "received": received_today,

            "expired": expired_today,

            "unmet_demand": remaining_demand
        })

    # 10. Provera konzistentnosti simulacije

    final_stock = sum(
        batch["available_quantity"]
        for batch in batches
    )

    assert math.isclose(

        initial_stock + total_received,

        total_fulfilled
        + total_expired
        + final_stock,

        abs_tol=1e-6
    )

    assert math.isclose(

        total_demand,

        total_fulfilled + total_unmet,

        abs_tol=1e-6
    )

    pending_quantity = sum(
        order["quantity"]
        for order in pending_orders
    )

    assert math.isclose(
        total_ordered,
        total_received + pending_quantity,
        abs_tol=1e-6
    )

    # 11. Konacne metrike

    return {

        "strategy": strategy,

        "stockout_days": stockout_days,

        "total_demand": total_demand,

        "unmet_demand": round(
            total_unmet, 2
        ),

        "fill_rate": round(
            total_fulfilled
            / total_demand * 100, 2
        ) if total_demand > 0 else None,

        "expired_stock": round(
            total_expired, 2
        ),

        "average_inventory": round(
            float(np.mean([
                day["remaining_stock"]
                for day in timeline
            ])), 2
        ),

        "total_ordered": total_ordered,

        "total_received": total_received,

        "pending_quantity": pending_quantity,

        "number_of_orders": number_of_orders,

        "final_stock": round(final_stock, 2),

        "timeline": timeline
    }


# 12. Pokretanje kompletne evaluacije

if __name__ == "__main__":

    start = perf_counter()

    demand = generate_demand()

    forecasts = prepare_forecasts(demand)

    results = []

    for strategy in [
        "TRADITIONAL",
        "CHRONOS",
        "MEDISIGHT"
    ]:

        result = simulate_strategy(
            strategy,
            demand,
            forecasts
        )

        results.append(result)

        print(f"\nSTRATEGY: {strategy}")

        for key, value in result.items():

            if key != "timeline":

                print(f"{key}: {value}")

    # Cuvanje rezultata za prezentaciju

    with open(
        "simulation_results.json",
        "w",
        encoding="utf-8"
    ) as file:

        json.dump(
            results,
            file,
            indent=2,
            allow_nan=False
        )

    print(
        f"\nExecution time: "
        f"{perf_counter() - start:.2f} seconds"
    )

    print("\nAll consistency tests passed!")
