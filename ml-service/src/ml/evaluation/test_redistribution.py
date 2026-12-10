from optimization.redistribution import (
    optimize_redistribution
)


recipient = {

    "as_of_date": "2026-11-04",

    "available_stock": 110,

    "daily_forecast": [25] * 7,

    "safety_stock": 12,

    "lead_time_days": 4,

    "coverage_days": 7,

    "batches": [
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

    "expected_deliveries": [
        {
            "expected_date": "2026-11-09",
            "quantity": 40
        }
    ]
}


def make_donor(stock):

    return {
        "location_id": 2,

        "available_stock": stock,

        "daily_forecast": [10] * 7,

        "safety_stock": 10,

        "expected_deliveries": [],

        "batches": [
            {
                "batch_id": 20,
                "expiry_date": "2027-10-01",
                "available_quantity": stock
            }
        ]
    }


def print_summary(result):

    for key, value in result.items():

        if key != "final_procurement":
            print(f"{key}: {value}")


# TEST 1 - Delimicna preraspodela

print("\nTEST 1 - PARTIAL TRANSFER")

result = optimize_redistribution(
    recipient,
    [make_donor(100)],
    destination_location_id=1
)

print_summary(result)

# 42 -> 37 (i 22 -> 17): datum isteka = poslednji upotrebljivi dan,
# pa se 5 jedinica serije sa rokom 2026-11-06 koristi i tog dana.
assert result["original_purchase_quantity"] == 37

assert result["total_transferred"] == 20

assert result["final_purchase_quantity"] == 17

assert result["purchase_reduction"] == 20

assert result["transfers"][0]["donor_remains_safe"]


# TEST 2 - Potpuna zamena nabavke

print("\nTEST 2 - FULL TRANSFER")

result = optimize_redistribution(
    recipient,
    [make_donor(200)],
    destination_location_id=1
)

print_summary(result)

assert result["total_transferred"] == 37

assert result["final_purchase_quantity"] == 0

assert result["remaining_deficit"] == 0


# TEST 3 - Donor nema visak

print("\nTEST 3 - UNSAFE DONOR")

result = optimize_redistribution(
    recipient,
    [make_donor(70)],
    destination_location_id=1
)

print_summary(result)

assert result["total_transferred"] == 0

assert result["final_purchase_quantity"] == 37


# TEST 4 - Nedovoljno podataka

print("\nTEST 4 - MISSING DONOR FORECAST")

donor = make_donor(200)

donor["daily_forecast"] = None

result = optimize_redistribution(
    recipient,
    [donor],
    destination_location_id=1
)

print_summary(result)

assert result["total_transferred"] == 0

assert result["final_purchase_quantity"] == 37

assert len(result["skipped_locations"]) == 1


print("\nAll tests passed!")
