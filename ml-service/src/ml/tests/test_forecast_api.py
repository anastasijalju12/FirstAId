import json
from datetime import date, timedelta
from urllib.request import Request, urlopen
from time import perf_counter

import numpy as np


# Generisanje 180 dana istorijske potrosnje
rng = np.random.default_rng(42)
days = np.arange(180)

history = np.maximum(
    0,
    15
    + 0.04 * days
    + 3 * np.sin(2 * np.pi * days / 7)
    + rng.normal(0, 1.5, len(days))
).round()

end_date = date(2026, 12, 8)
start_date = end_date - timedelta(days=179)

observations = [
    {
        "date": (start_date + timedelta(days=i)).isoformat(),
        "quantity": float(quantity)
    }
    for i, quantity in enumerate(history)
]

# Ulaz prema ML_CONTRACT.md
payload = {
    "schema_version": "1.0",
    "request_id": "fc-test-001",
    "frequency": "DAILY",

    "series": {
        "resource_id": 12,
        "category_code": "N02BE01",
        "aggregation_level": "PRODUCT",
        "measurement_type": "CONSUMPTION",
        "unit": "packages",
        "source": "INVENTORY_HISTORY"
    },

    "location_id": 1,
    "historical_observations": observations,
    "forecast_horizons": [7, 14, 30],

    "context": {
        "seasonal_factors": None,
        "epidemiological_factors": None,
        "patient_count": None,
        "planned_interventions": None
    },

    "inventory": {
        "current_stock": 120,
        "reserved_stock": 10,
        "available_stock": 110,
        "lead_time_days": 4,
        "expected_deliveries": []
    },

    "metadata": {
        "history_days": 180,
        "as_of_date": end_date.isoformat()
    }
}

# Slanje HTTP zahteva
request = Request(
    "http://127.0.0.1:8001/ml/forecast",
    data=json.dumps(payload).encode("utf-8"),
    headers={"Content-Type": "application/json"},
    method="POST"
)

start = perf_counter()

with urlopen(request, timeout=120) as response:
    result = json.loads(response.read())

elapsed = perf_counter() - start

# Provera osnovne ispravnosti odgovora
assert result["request_id"] == payload["request_id"]
assert result["schema_version"] == "1.0"
assert result["model"]["is_simulated"] is False

assert sorted(
    point["horizon_days"]
    for point in result["forecast"]
) == [7, 14, 30]

daily = result["metadata"]["daily_forecast"]

assert len(daily) == 30
assert all(value >= 0 for value in daily)

for point in result["forecast"]:
    horizon = point["horizon_days"]
    assert abs(
        point["predicted_quantity"] - sum(daily[:horizon])
    ) < 0.011

print(json.dumps(result, indent=2))
print(f"\nExecution time: {elapsed:.2f} seconds")
print("All tests passed!")
