import json

from risk.inventory_risk import simulate_inventory


result = simulate_inventory(

    as_of_date="2026-11-04",

    available_stock=110,

    daily_forecast=[25] * 7,

    safety_stock=12,

    batches=[
        {
            "batch_id": 7,
            "expiry_date": "2026-11-06",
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
            "expected_date": "2026-11-09",
            "quantity": 40
        }
    ]
)


print(json.dumps(result, indent=2))


# Datum isteka = poslednji upotrebljivi dan: serija 7 (rok 2026-11-06)
# troši se i 06.11, pa ništa ne istekne, a nestašica počinje dan kasnije.
assert result["first_shortage_date"] == "2026-11-11"

assert result["first_below_safety_date"] == "2026-11-08"

assert result["total_expired_quantity"] == 0

assert result["total_unmet_demand"] == 25

print("\nAll tests passed!")
