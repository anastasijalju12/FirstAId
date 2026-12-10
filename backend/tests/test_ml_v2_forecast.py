"""ML contract v2, forecasting: planning policy and cutoff sent, daily series + calibration validated and stored."""

import json
from datetime import timedelta

import httpx
import pytest

from app.api.deps import get_ml_client
from app.core.config import get_settings
from app.integrations.http_ml_client import HttpMLClient
from app.main import app
from tests.helpers import TODAY, create_medicine, receive

API = "/api/v1"
YESTERDAY = TODAY - timedelta(days=1)


@pytest.fixture
def v2():
    s = get_settings()
    old = s.ml_schema_version
    s.ml_schema_version = "2.0"
    yield
    s.ml_schema_version = old


@pytest.fixture
def fake_ml():
    calls, state = [], {}

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        calls.append(body)
        return state["handler"](body)

    app.dependency_overrides[get_ml_client] = lambda: HttpMLClient("http://ml.test",
                                                                   transport=httpx.MockTransport(handler))
    yield calls, state
    app.dependency_overrides.pop(get_ml_client, None)


def v2_response(body, daily=None, calibration="auto", **tweak):
    daily = daily if daily is not None else [2.0] * 30
    policy = body.get("planning_policy")
    if calibration == "auto":
        calibration = None if policy is None else {
            "alpha": 0.5, "historical_bias": 0.2, "backtesting_windows": 30,
            "lead_time_days": body["inventory"]["lead_time_days"], "criticality": policy["criticality"],
            "minimum_required_stock": policy["minimum_required_stock"], "safety_stock": 12, "reorder_point": 20,
            "safety_stock_details": {"safety_stock": 12, "statistical_stock": 12, "service_level": 0.99,
                                     "sample_size": 15, "method": "EMPIRICAL_ERROR_QUANTILE", "limited_data": True},
        }
    resp = {
        "schema_version": "2.0", "request_id": body["request_id"],
        "series": {k: body["series"][k] for k in ("resource_id", "category_code", "aggregation_level")},
        "forecast": [{"horizon_days": h, "predicted_quantity": round(sum(daily[:h]), 2), "lower_bound": None,
                      "upper_bound": None} for h in body["forecast_horizons"]],
        "model": {"name": "amazon/chronos-bolt-tiny", "version": "2.0", "is_simulated": False},
        "generated_at": "2026-12-10T06:00:00Z",
        "metadata": {"forecast_date": (YESTERDAY + timedelta(days=1)).isoformat(), "daily_forecast": daily,
                     "raw_daily_forecast": daily, "calibration": calibration, "warnings": ["limited data"]},
    }
    resp.update(tweak)
    return httpx.Response(200, json=resp)


def setup_pair(client, world, *, policy=True):
    med = create_medicine(client)
    assert receive(client, med["id"], world["ward"], 100, batch="B1").status_code == 201
    if policy:
        r = client.put(f"{API}/planning-policies", json={
            "resource_id": med["id"], "criticality": "HIGH", "minimum_required_stock": 10, "coverage_days": 7,
            "lead_time_days": 4, "lead_time_source": "INSTITUTION"})
        assert r.status_code == 200, r.text
    return med


def test_v2_request_and_stored_run(client, world, v2, fake_ml):
    calls, state = fake_ml
    state["handler"] = v2_response
    med = setup_pair(client, world)
    client.post(f"{API}/supplier-offers", json={"supplier_id": world["supplier"], "resource_id": med["id"],
                                                "unit_price": 1, "lead_time_days": 2, "minimum_order_quantity": 1})
    r = client.post(f"{API}/forecasts/generate", json={"resource_id": med["id"], "location_id": world["ward"]})
    assert r.status_code == 201, r.text
    sent = calls[0]
    assert sent["schema_version"] == "2.0" and sent["as_of_date"] == YESTERDAY.isoformat()
    assert sent["planning_policy"] == {"criticality": "HIGH", "minimum_required_stock": 10, "coverage_days": 7,
                                       "tracks_expiry": True, "lead_time_source": "INSTITUTION"}
    assert sent["inventory"]["lead_time_days"] == 4  # the policy's, not the supplier offer's 2
    run = r.json()["run"]
    assert run["schema_version"] == "2.0" and run["as_of_date"] == YESTERDAY.isoformat()
    assert len(run["daily_forecast"]) == 30 and run["calibration"]["safety_stock"] == 12
    assert run["warnings"] == ["limited data"] and run["is_simulated"] is False
    view = client.get(f"{API}/forecasts/{med['id']}", params={"location_id": world["ward"]}).json()
    assert view["latest_run"]["calibration"]["reorder_point"] == 20


def test_v2_without_policy_is_forecast_only(client, world, v2, fake_ml):
    calls, state = fake_ml
    state["handler"] = v2_response
    med = setup_pair(client, world, policy=False)
    r = client.post(f"{API}/forecasts/generate", json={"resource_id": med["id"], "location_id": world["ward"]})
    assert r.status_code == 201, r.text
    assert calls[0]["planning_policy"] is None and calls[0]["inventory"]["lead_time_days"] is None
    assert r.json()["run"]["calibration"] is None


@pytest.mark.parametrize("handler, reason", [
    (lambda b: v2_response(b, schema_version="1.0"), "schema_version"),
    (lambda b: v2_response(b, daily=[2.0] * 10), "shorter"),
    (lambda b: httpx.Response(200, json={**json.loads(v2_response(b).content),
                                         "forecast": [{"horizon_days": h, "predicted_quantity": 1}
                                                      for h in b["forecast_horizons"]]}), "not the sum"),
    (lambda b: httpx.Response(200, json={**json.loads(v2_response(b).content),
                                         "metadata": {"daily_forecast": [1.0] * 30}}), "metadata"),
])
def test_v2_invalid_responses_are_rejected(client, world, v2, fake_ml, handler, reason):
    _, state = fake_ml
    state["handler"] = handler
    med = setup_pair(client, world)
    r = client.post(f"{API}/forecasts/generate", json={"resource_id": med["id"], "location_id": world["ward"]})
    assert r.status_code == 502 and reason in r.json()["detail"], r.text
    assert client.get(f"{API}/forecasts").json() == []


def test_v2_calibration_for_another_policy_is_rejected(client, world, v2, fake_ml):
    _, state = fake_ml

    def wrong(body):
        resp = json.loads(v2_response(body).content)
        resp["metadata"]["calibration"]["lead_time_days"] = 9
        return httpx.Response(200, json=resp)

    state["handler"] = wrong
    med = setup_pair(client, world)
    r = client.post(f"{API}/forecasts/generate", json={"resource_id": med["id"], "location_id": world["ward"]})
    assert r.status_code == 502 and "different policy" in r.json()["detail"]


def test_v1_request_has_no_v2_fields(client, world, fake_ml):
    calls, state = fake_ml
    state["handler"] = lambda b: httpx.Response(200, json={
        "request_id": b["request_id"], "series": {"resource_id": b["series"]["resource_id"], "category_code": None,
                                                  "aggregation_level": "PRODUCT"},
        "forecast": [{"horizon_days": h, "predicted_quantity": h} for h in b["forecast_horizons"]],
        "model": {"name": "m", "version": "1", "is_simulated": False}, "generated_at": "2026-12-10T06:00:00Z"})
    med = setup_pair(client, world)
    r = client.post(f"{API}/forecasts/generate", json={"resource_id": med["id"], "location_id": world["ward"]})
    assert r.status_code == 201, r.text
    assert "planning_policy" not in calls[0] and "as_of_date" not in calls[0]
    assert r.json()["run"]["schema_version"] == "1.0"


def test_mock_v2_forecast(client, world, v2):
    med = setup_pair(client, world)
    r = client.post(f"{API}/forecasts/generate", json={"resource_id": med["id"], "location_id": world["ward"]})
    assert r.status_code == 201, r.text
    run = r.json()["run"]
    assert run["is_simulated"] is True and run["calibration"]["safety_stock_details"]["method"] == "SIMULATED"
