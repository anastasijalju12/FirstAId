"""The conventions agreed with the backend (10.12.2026), on the engine itself."""

from optimization.procurement import optimize_procurement
from optimization.redistribution import take_batches
from risk.inventory_risk import simulate_inventory
from datetime import date


def test_expiry_date_is_the_last_usable_day():
    result = simulate_inventory(
        as_of_date="2026-11-04", available_stock=30, daily_forecast=[10, 10, 10], safety_stock=0,
        batches=[{"batch_id": 1, "expiry_date": "2026-11-06", "available_quantity": 30}],
    )
    # usable on 11-05 and 11-06 (its expiry day), expired from 11-07
    days = result["timeline"]
    assert [d["expired_quantity"] for d in days] == [0, 0, 10]
    assert result["first_shortage_date"] == "2026-11-07"


def test_batch_expiring_on_the_cutoff_is_not_usable():
    result = simulate_inventory(
        as_of_date="2026-11-04", available_stock=30, daily_forecast=[10], safety_stock=0,
        batches=[{"batch_id": 1, "expiry_date": "2026-11-04", "available_quantity": 30}],
    )
    assert result["initial_expired_stock"] == 30 and result["first_shortage_date"] == "2026-11-05"


def test_transfer_takes_batches_usable_through_the_horizon():
    batches = [{"batch_id": 1, "expiry_date": "2026-12-04", "available_quantity": 5},
               {"batch_id": 2, "expiry_date": "2026-12-03", "available_quantity": 5}]
    _, moved = take_batches(batches, 5, date(2026, 12, 4))
    assert [b["batch_id"] for b in moved] == [1]  # usable on the limit day itself


def test_earliest_order_date_moves_the_order_and_its_arrival():
    common = dict(as_of_date="2026-11-04", available_stock=10, daily_forecast=[10] * 30, safety_stock=5,
                  lead_time_days=3, coverage_days=7)
    default = optimize_procurement(**common)
    later = optimize_procurement(**common, earliest_order_date="2026-11-05")
    assert default["recommended_order_date"] == "2026-11-04"
    assert later["recommended_order_date"] == "2026-11-05" and later["expected_arrival"] == "2026-11-08"
    assert later["urgent"] is True
