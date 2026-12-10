import numpy as np

from decision_engine.calibration import (
    calibrate_resource
)


rng = np.random.default_rng(42)

days = np.arange(300)

history = np.maximum(
    0,
    15
    + 0.04 * days
    + 3 * np.sin(2 * np.pi * days / 7)
    + rng.normal(0, 1.5, len(days))
).round()


result = calibrate_resource(

    history=history,

    lead_time_days=4,

    minimum_required_stock=5,

    criticality="HIGH"
)


for key, value in result.items():

    if key not in [
        "raw_forecast",
        "daily_forecast"
    ]:

        print(f"{key}: {value}")


print("\nFORECASTS")

for horizon in [7, 14, 30]:

    raw = sum(
        result["raw_forecast"][:horizon]
    )

    adaptive = sum(
        result["daily_forecast"][:horizon]
    )

    print(f"\n{horizon} days")

    print("Raw:", round(raw, 2))
    print("Adaptive:", round(adaptive, 2))


assert 0 <= result["alpha"] <= 1

assert len(result["daily_forecast"]) == 30

assert all(
    value >= 0
    for value in result["daily_forecast"]
)

assert result["safety_stock"] >= 5

assert result["reorder_point"] >= (
    result["safety_stock"]
    + sum(result["daily_forecast"][:4])
)

print("\nAll tests passed!")
