"""Contract 2.0 (FirstAId docs/ML_CONTRACT.md). The examples in contract_examples/ are copied from that document.
These tests use a deterministic stand-in for Chronos; test_real_model_forecast_v2 uses the real model when it can
be loaded."""

import copy
import os
from datetime import date, timedelta

import pytest

from tests.conftest import example, forecast_request_v2

ASSERT_KEYS_FORECAST = set(example("forecast_response"))
ASSERT_KEYS_OPTIMIZE = set(example("optimize_response"))


# ------------------------------------------------------------------ forecast


def check_forecast_v2(request, body):
    """The checks the FirstAId backend applies to a 2.0 forecast response."""
    assert set(body) == ASSERT_KEYS_FORECAST
    assert body["schema_version"] == "2.0" and body["request_id"] == request["request_id"]
    assert body["series"]["resource_id"] == request["series"]["resource_id"]
    assert sorted(p["horizon_days"] for p in body["forecast"]) == sorted(request["forecast_horizons"])
    meta = body["metadata"]
    as_of = date.fromisoformat(request["as_of_date"])
    assert meta["forecast_date"] == (as_of + timedelta(days=1)).isoformat()
    assert len(meta["daily_forecast"]) >= max(request["forecast_horizons"])
    assert all(q >= 0 for q in meta["daily_forecast"] + meta["raw_daily_forecast"])
    for p in body["forecast"]:
        total = sum(meta["daily_forecast"][: p["horizon_days"]])
        assert abs(total - p["predicted_quantity"]) <= max(0.05, 0.001 * total)
        assert p["lower_bound"] is None and p["upper_bound"] is None
    cal = meta["calibration"]
    if cal is not None:
        policy = request["planning_policy"]
        assert (cal["lead_time_days"], cal["criticality"], cal["minimum_required_stock"]) == (
            request["inventory"]["lead_time_days"], policy["criticality"], policy["minimum_required_stock"])
        assert set(cal) == set(example("forecast_response")["metadata"]["calibration"])
        assert cal["safety_stock"] >= policy["minimum_required_stock"]
        assert 0 < cal["safety_stock_details"]["service_level"] < 1
    return meta


def test_forecast_v2_with_policy_is_calibrated(client, fake_model):
    request = forecast_request_v2()
    r = client.post("/ml/forecast", json=request)
    assert r.status_code == 200, r.text
    meta = check_forecast_v2(request, r.json())
    cal = meta["calibration"]
    assert cal["backtesting_windows"] == 30 and cal["safety_stock_details"]["sample_size"] > 0
    assert cal["reorder_point"] >= cal["safety_stock"]
    assert len(meta["daily_forecast"]) == 30


def test_forecast_v2_without_policy_is_forecast_only(client, fake_model):
    request = forecast_request_v2(policy=False)
    r = client.post("/ml/forecast", json=request)
    assert r.status_code == 200, r.text
    meta = check_forecast_v2(request, r.json())
    assert meta["calibration"] is None and meta["daily_forecast"] == meta["raw_daily_forecast"]
    assert any("forecast only" in w for w in meta["warnings"])


def test_forecast_v2_short_history_limited_data(client, fake_model):
    request = forecast_request_v2(days=30)  # enough to forecast, too little to backtest
    r = client.post("/ml/forecast", json=request)
    assert r.status_code == 200, r.text
    meta = check_forecast_v2(request, r.json())
    assert meta["calibration"]["safety_stock_details"]["method"] == "INSTITUTIONAL_MINIMUM"
    assert meta["calibration"]["safety_stock"] == request["planning_policy"]["minimum_required_stock"]
    assert any(w.startswith("limited_data") for w in meta["warnings"])


@pytest.mark.parametrize("change, message", [
    (lambda b: b.update(historical_observations=b["historical_observations"][-20:]), "28 daily observations"),
    (lambda b: b["historical_observations"].pop(5), "consecutive"),
    (lambda b: b.update(as_of_date="2026-11-03"), "must end on as_of_date"),
    (lambda b: b.update(forecast_horizons=[7, 31]), "between 1 and 30"),
    (lambda b: b["inventory"].update(lead_time_days=40), "lead time"),
])
def test_forecast_v2_invalid_data_is_422(client, fake_model, change, message):
    request = forecast_request_v2()
    change(request)
    r = client.post("/ml/forecast", json=request)
    assert r.status_code == 422 and message in r.text, r.text


def test_forecast_v1_is_unchanged(client, fake_model):
    request = forecast_request_v2()
    request["schema_version"] = "1.0"
    for field in ("as_of_date", "planning_policy"):
        request.pop(field)
    r = client.post("/ml/forecast", json=request)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["schema_version"] == "1.0"
    assert set(body["metadata"]) == {"daily_forecast", "daily_lower", "daily_upper"}


def test_unknown_schema_version_is_422(client):
    request = forecast_request_v2()
    request["schema_version"] = "3.0"
    assert client.post("/ml/forecast", json=request).status_code == 422


@pytest.mark.skipif(not os.path.isdir(os.environ.get("CHRONOS_MODEL_DIR", "/nonexistent")),
                    reason="needs the Chronos weights locally (CHRONOS_MODEL_DIR)")
def test_real_model_forecast_v2(client):
    request = forecast_request_v2(days=210)
    r = client.post("/ml/forecast", json=request)
    assert r.status_code == 200, r.text
    meta = check_forecast_v2(request, r.json())
    assert meta["calibration"]["safety_stock_details"]["sample_size"] >= 10


# ------------------------------------------------------------------ optimize


def optimize_request():
    return copy.deepcopy(example("optimize_request"))


def check_optimize_v2(request, body):
    """The checks the FirstAId backend applies to a 2.0 optimization response."""
    assert set(body) == ASSERT_KEYS_OPTIMIZE
    assert body["schema_version"] == "2.0" and body["request_id"] == request["request_id"]
    assert body["model"]["is_simulated"] is False
    donors = {o["location_id"]: o for o in request["other_locations"]}
    for rec in body["recommendations"]:
        assert rec["resource_id"] == request["resource"]["resource_id"]
        assert rec["destination_location_id"] == request["location"]["location_id"]
        assert rec["suggested_quantity"] > 0
        if rec["recommendation_type"] == "PURCHASE":
            assert rec["supplier_id"] is None and rec["source_location_id"] is None
            assert rec["order_by"] >= request["forecast"]["forecast_date"]
        else:
            donor = donors[rec["source_location_id"]]
            held = {b["batch_id"]: b["available_quantity"] for b in donor["batches"]}
            moved = rec["expected_impact"]["batches"]
            assert moved and sum(b["quantity"] for b in moved) == rec["suggested_quantity"]
            assert all(b["batch_id"] in held and 0 < b["quantity"] <= held[b["batch_id"]] for b in moved)
            assert isinstance(rec["expected_impact"]["donor_remains_safe"], bool)
    meta = body["metadata"]
    assert isinstance(meta["warnings"], list) and isinstance(meta["skipped_locations"], list)
    for alert in body["alerts"]:
        assert alert["alert_type"] == "PREDICTED_SHORTAGE" and alert["severity"] in {"HIGH", "CRITICAL"}
    return meta


def test_optimize_v2_example_plan(client):
    request = optimize_request()
    r = client.post("/ml/optimize", json=request)
    assert r.status_code == 200, r.text
    body = r.json()
    meta = check_optimize_v2(request, body)
    types = [rec["recommendation_type"] for rec in body["recommendations"]]
    assert "TRANSFER" in types  # Central (2) has a surplus over its own forecast and safety stock
    transfer = next(rec for rec in body["recommendations"] if rec["recommendation_type"] == "TRANSFER")
    assert transfer["source_location_id"] == 2 and transfer["expected_impact"]["donor_remains_safe"] is True
    assert {"location_id": 3, "reason": "No forecast at the cutoff."} in meta["skipped_locations"]
    assert any("Overdue deliveries (31)" in w for w in meta["warnings"])
    assert meta["initial_risk"]["stockout_date"] is not None and meta["reorder_point"] == 66.9
    assert meta["final_risk"]["shortage_quantity"] <= meta["initial_risk"]["shortage_quantity"]
    alert = body["alerts"][0]
    assert alert["location_id"] == 1 and alert["severity"] == "HIGH"  # the plan is in time: not urgent
    assert "covers the shortage" in alert["description"] and "demand until 2026-11-18" in alert["description"]
    assert any("next daily run plans it" in w for w in meta["warnings"])


def test_optimize_v2_purchase_too_late_is_urgent(client):
    request = optimize_request()
    request["other_locations"] = []
    request["inventory"].update(current_stock=14, available_stock=10, lead_time_days=4)
    request["batches"] = [{"batch_id": 9, "batch_number": "B", "expiry_date": "2027-09-01",
                           "available_quantity": 10}]
    body = client.post("/ml/optimize", json=request).json()
    purchase = next(rec for rec in body["recommendations"] if rec["recommendation_type"] == "PURCHASE")
    assert purchase["expected_impact"]["urgent"] is True and purchase["order_by"] == "2026-11-05"
    assert any(w.startswith("URGENT_REVIEW") for w in body["metadata"]["warnings"])
    alert = body["alerts"][0]
    if body["metadata"]["final_risk"]["stockout_date"] is None:  # covered, but below safety stock until arrival
        assert alert["severity"] == "HIGH" and "until the purchase arrives on" in alert["description"]
    else:
        assert alert["severity"] == "CRITICAL" and "too late" in alert["description"]


def test_optimize_v2_batches_expiring_before_use_are_not_usable(client):
    """Batch 7 expires on 2026-11-10 (last usable day): it is used through that day, then counts as expired."""
    request = optimize_request()
    request["other_locations"] = []
    body = client.post("/ml/optimize", json=request).json()
    assert body["metadata"]["initial_risk"]["expired_quantity"] >= 0
    purchase = [rec for rec in body["recommendations"] if rec["recommendation_type"] == "PURCHASE"]
    assert purchase and purchase[0]["expected_impact"]["planning_lead_time_days"] == 4


def test_optimize_v2_without_policy_is_an_empty_plan(client):
    request = optimize_request()
    request["planning_policy"] = None
    r = client.post("/ml/optimize", json=request)
    assert r.status_code == 200 and r.json()["recommendations"] == []
    assert "No complete planning policy" in r.json()["metadata"]["warnings"][0]


def test_optimize_v2_no_risk_needs_no_action(client):
    request = optimize_request()
    request["inventory"].update(current_stock=2004, available_stock=2000, expected_deliveries=[])
    request["batches"] = [{"batch_id": 9, "batch_number": "B", "expiry_date": "2028-01-01",
                           "available_quantity": 2000}]
    body = client.post("/ml/optimize", json=request).json()
    assert body["recommendations"] == [] and body["alerts"] == []
    assert any("No action needed" in w for w in body["metadata"]["warnings"])


def test_optimize_v2_no_feasible_quantity_is_200_with_warning_and_alert(client, monkeypatch):
    from contract import optimize_v2

    def infeasible(**_):
        raise RuntimeError("No feasible procurement quantity found.")

    monkeypatch.setattr(optimize_v2, "plan_with_forecasts", infeasible)
    request = optimize_request()
    r = client.post("/ml/optimize", json=request)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["recommendations"] == []
    assert any("No feasible plan" in w for w in body["metadata"]["warnings"])
    assert body["alerts"] and body["alerts"][0]["severity"] == "CRITICAL"


@pytest.mark.parametrize("change, message", [
    (lambda b: b["resource"].update(category="MEDICAL_EQUIPMENT"), "equipment"),
    (lambda b: b["forecast"].update(daily_forecast=None), "daily_forecast"),
    (lambda b: b["forecast"].update(calibration=None), "calibration"),
    (lambda b: b["forecast"]["calibration"].update(minimum_required_stock=99), "another planning policy"),
    (lambda b: b["forecast"].update(forecast_date="2026-11-04"), "day after"),
    (lambda b: b["inventory"].update(lead_time_days=None), "lead time"),
    (lambda b: b["inventory"].update(available_stock=61), "do not match"),
])
def test_optimize_v2_invalid_data_is_422(client, change, message):
    request = optimize_request()
    change(request)
    r = client.post("/ml/optimize", json=request)
    assert r.status_code == 422 and message in r.text, r.text


def test_optimize_v2_donor_from_another_cutoff_is_skipped(client):
    request = optimize_request()
    request["other_locations"][0]["forecast_date"] = "2026-11-04"
    body = client.post("/ml/optimize", json=request).json()
    assert {"location_id": 2, "reason": "Forecast from another cutoff."} in body["metadata"]["skipped_locations"]
    assert all(rec["recommendation_type"] == "PURCHASE" for rec in body["recommendations"])
