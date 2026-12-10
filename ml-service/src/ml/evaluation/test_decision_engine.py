import json
import numpy as np

from time import perf_counter

from decision_engine.engine import analyze_resource


rng = np.random.default_rng(42)

days = np.arange(300)


# Istorija potrosnje prve lokacije

recipient_history = np.maximum(
    0,
    15
    + 0.04 * days
    + 3 * np.sin(2 * np.pi * days / 7)
    + rng.normal(0, 1.5, len(days))
).round().tolist()


# Istorija potrosnje druge lokacije

donor_history = np.maximum(
    0,
    8
    + 0.01 * days
    + 2 * np.sin(2 * np.pi * days / 7)
    + rng.normal(0, 1, len(days))
).round().tolist()


start = perf_counter()


result = analyze_resource(

    resource_id=12,

    destination_location_id=1,

    history=recipient_history,

    as_of_date="2026-12-09",

    available_stock=110,

    lead_time_days=4,

    minimum_required_stock=10,

    criticality="HIGH",

    forecast_horizon=30,

    coverage_days=7,

    batches=[
        {
            "batch_id": 7,
            "expiry_date": "2026-12-12",
            "available_quantity": 30
        },
        {
            "batch_id": 9,
            "expiry_date": "2027-09-01",
            "available_quantity": 80
        }
    ],

    expected_deliveries=[
        {
            "expected_date": "2026-12-14",
            "quantity": 40
        }
    ],

    other_locations=[
        {
            "location_id": 2,

            "history": donor_history,

            "available_stock": 400,

            "lead_time_days": 4,

            "minimum_required_stock": 10,

            "criticality": "MEDIUM",

            "expected_deliveries": [],

            "batches": [
                {
                    "batch_id": 20,
                    "expiry_date": "2027-10-01",
                    "available_quantity": 400
                }
            ]
        }
    ]
)


elapsed = perf_counter() - start


# Prikaz rezultata

print("\nFORECAST")

print(json.dumps(
    result["forecast"],
    indent=2
))


print("\nCALIBRATION")

print("Alpha:", result["calibration"]["alpha"])

print("Bias:", result["calibration"]["historical_bias"])

print("Safety stock:", result["safety_stock"])

print("Reorder point:", result["reorder_point"])


print("\nINITIAL RISK")

print(
    "Shortage date:",
    result["initial_risk"]["first_shortage_date"]
)

print(
    "Below safety date:",
    result["initial_risk"]["first_below_safety_date"]
)


print("\nRECOMMENDATIONS")

print(json.dumps(
    result["recommendations"],
    indent=2
))


print("\nEXPECTED IMPACT")

print(json.dumps(
    result["expected_impact"],
    indent=2
))


print("\nWARNINGS")

print(json.dumps(
    result["warnings"],
    indent=2
))


# Provera rezultata

assert len(result["forecast"]) == 3

assert len(
    result["calibration"]["daily_forecast"]
) == 30

assert result["safety_stock"] >= 10

assert all(
    recommendation["suggested_quantity"] > 0
    for recommendation in result["recommendations"]
)

assert all(
    recommendation["donor_remains_safe"]
    for recommendation in result["recommendations"]
    if recommendation["recommendation_type"] == "TRANSFER"
)

assert (
    result["expected_impact"]["unmet_demand_after"]
    <= result["expected_impact"]["unmet_demand_before"]
)

# Provera da se kompletan rezultat
# moze serijalizovati u JSON

json.dumps(result, allow_nan=False)


print(f"\nExecution time: {elapsed:.2f} seconds")

print("\nAll tests passed!")
