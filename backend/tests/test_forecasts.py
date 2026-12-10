"""Forecast generation and optimization through the API, with the mock and with the HTTP client."""

import json
from datetime import datetime, time, timedelta, timezone

import httpx
import pytest

from app.integrations.http_ml_client import HttpMLClient
from app.integrations.ml_client import get_ml_client
from app.main import app
from app.schemas.inventory import ConsumptionCreate, ReceiptCreate
from app.services import inventory_service
from tests.helpers import TODAY, create_equipment, create_medicine


def at(days_ago: int) -> datetime:
    return datetime.combine(TODAY - timedelta(days=days_ago), time(10), tzinfo=timezone.utc)


def history(db, resource_id, location_id, daily: dict[int, int], start_days_ago: int, batch: str | None = "B1"):
    """Receive stock `start_days_ago` days ago, then consume `daily[days_ago]` on those days."""
    inventory_service.receive(
        db,
        ReceiptCreate(resource_id=resource_id, location_id=location_id, quantity=1000, batch_number=batch,
                      expiry_date=TODAY + timedelta(days=400) if batch else None),
        occurred_at=at(start_days_ago),
    )
    for days_ago, qty in sorted(daily.items(), reverse=True):
        inventory_service.consume(
            db,
            ConsumptionCreate(resource_id=resource_id, location_id=location_id, quantity=qty,
                              consumption_date=TODAY - timedelta(days=days_ago)),
            occurred_at=at(days_ago),
        )


@pytest.fixture
def http_ml():
    """Point the app at an HttpMLClient whose transport is a fake ML service."""
    calls: list[tuple[str, dict]] = []
    state = {"handler": None}

    def transport_handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        calls.append((request.url.path, body))
        return state["handler"](request.url.path, body)

    client = HttpMLClient("http://ml.test", transport=httpx.MockTransport(transport_handler))
    app.dependency_overrides[get_ml_client] = lambda: client
    yield calls, state
    app.dependency_overrides.pop(get_ml_client, None)


def fake_forecast(path, body, **tweak):
    resp = {
        "request_id": body["request_id"],
        "series": {k: body["series"][k] for k in ("resource_id", "category_code", "aggregation_level")},
        "forecast": [{"horizon_days": h, "predicted_quantity": 2.0 * h, "lower_bound": 1.5 * h, "upper_bound": 3.0 * h}
                     for h in body["forecast_horizons"]],
        "model": {"name": "PERSON2_MODEL", "version": "0.3", "is_simulated": False},
        "generated_at": "2026-12-09T12:00:00Z",
    }
    resp.update(tweak)
    return httpx.Response(200, json=resp)


# ----------------------------------------------------------------- mock ML


def test_generate_forecast_with_mock(client, world, db):
    med = create_medicine(client)
    history(db, med["id"], world["ward"], {5: 10, 4: 6, 2: 8}, start_days_ago=6)
    r = client.post("/api/v1/forecasts/generate", json={"resource_id": med["id"], "location_id": world["ward"]})
    assert r.status_code == 201, r.text
    out = r.json()
    # history starts when tracking started (6 days ago) and ends at the planning cutoff (yesterday, the last
    # completed day); days without consumption are real zeros
    assert [p["quantity"] for p in out["history"]] == [0, 10, 6, 0, 8, 0]
    assert out["history"][-1]["date"] == (TODAY - timedelta(days=1)).isoformat()
    run = out["run"]
    assert run["is_simulated"] is True and run["model_name"] == "MOCK_MODEL"
    assert [p["horizon_days"] for p in run["points"]] == [7, 14, 30]
    rate = 24 / 6
    assert run["points"][0]["predicted_quantity"] == pytest.approx(round(rate * 7, 1))
    stored = client.get("/api/v1/forecasts", params={"resource_id": med["id"]}).json()
    assert len(stored) == 3 and {f["request_id"] for f in stored} == {run["request_id"]}
    view = client.get(f"/api/v1/forecasts/{med['id']}", params={"location_id": world["ward"]}).json()
    assert view["latest_run"]["request_id"] == run["request_id"]


def test_forecast_without_history_and_validation(client, world):
    med = create_medicine(client)
    r = client.post("/api/v1/forecasts/generate", json={"resource_id": med["id"]})
    assert r.status_code == 201
    assert r.json()["history"] == [] and r.json()["run"]["points"][0]["predicted_quantity"] == 0
    assert client.post("/api/v1/forecasts/generate", json={}).status_code == 422
    assert client.post("/api/v1/forecasts/generate", json={"resource_id": med["id"],
                                                           "horizons": [0]}).status_code == 422
    # Reusable equipment is not forecast by the ML component (agreed with person 2, 10.12.2026).
    eq = create_equipment(client)
    r = client.post("/api/v1/forecasts/generate", json={"resource_id": eq["id"]})
    assert r.status_code == 422 and "equipment" in r.json()["detail"]
    assert client.post("/api/v1/forecasts/generate", json={"resource_id": 999}).status_code == 404


def test_category_level_forecast(client, world, db, http_ml):
    calls, state = http_ml
    state["handler"] = fake_forecast
    a = create_medicine(client, code="A", atc="N02BE01")
    b = create_medicine(client, code="B", name="Paracetamol syrup", atc="N02BE51")
    create_medicine(client, code="C", name="Ibuprofen", atc="M01AE01")
    history(db, a["id"], world["ward"], {1: 4}, start_days_ago=2)
    history(db, b["id"], world["ward"], {1: 3}, start_days_ago=2, batch="B2")
    r = client.post("/api/v1/forecasts/generate", json={"category_code": "N02BE", "frequency": "WEEKLY"})
    assert r.status_code == 201, r.text
    sent = calls[0][1]
    assert sent["series"]["aggregation_level"] == "CATEGORY" and sent["series"]["resource_id"] is None
    assert sent["frequency"] == "WEEKLY"
    assert sum(o["quantity"] for o in sent["historical_observations"]) == 7  # A + B, not C
    assert r.json()["run"]["category_code"] == "N02BE"


# ---------------------------------------------------------------- HTTP ML


def test_http_client_request_and_stored_result(client, world, db, http_ml):
    calls, state = http_ml
    state["handler"] = fake_forecast
    med = create_medicine(client)
    history(db, med["id"], world["ward"], {1: 5}, start_days_ago=3)
    client.post("/api/v1/deliveries", json={"supplier_id": world["supplier"], "resource_id": med["id"],
                                            "destination_location_id": world["ward"], "quantity": 40,
                                            "expected_date": (TODAY + timedelta(days=2)).isoformat()})
    r = client.post("/api/v1/forecasts/generate",
                    json={"resource_id": med["id"], "location_id": world["ward"], "horizons": [30, 7]})
    assert r.status_code == 201, r.text
    path, sent = calls[0]
    assert path == "/ml/forecast"
    assert sent["schema_version"] == "1.0"
    assert sent["forecast_horizons"] == [7, 30]
    assert sent["context"] == {"seasonal_factors": None, "epidemiological_factors": None, "patient_count": None,
                               "planned_interventions": None}
    assert sent["inventory"]["current_stock"] == 995
    assert sent["inventory"]["expected_deliveries"][0]["quantity"] == 40  # listed, not added to stock
    run = r.json()["run"]
    assert run["is_simulated"] is False and run["model_name"] == "PERSON2_MODEL"


def test_forecast_sends_up_to_a_year_of_history_by_default(client, world, db, http_ml):
    """The ML calibration needs a long history; the page's chart range is not sent (owner's report, 10.12.2026)."""
    calls, state = http_ml
    state["handler"] = fake_forecast
    old = create_medicine(client, code="OLD")
    history(db, old["id"], world["ward"], {400: 3, 200: 4, 1: 5}, start_days_ago=420)
    new = create_medicine(client, code="NEW", name="Ibuprofen")
    history(db, new["id"], world["ward"], {100: 2, 1: 1}, start_days_ago=120, batch="B2")
    for med in (old, new):
        r = client.post("/api/v1/forecasts/generate", json={"resource_id": med["id"], "location_id": world["ward"]})
        assert r.status_code == 201, r.text
    sent_old, sent_new = calls[0][1], calls[1][1]
    assert len(sent_old["historical_observations"]) == 365  # capped at a year before the cutoff
    assert sent_old["historical_observations"][-1]["date"] == (TODAY - timedelta(days=1)).isoformat()
    assert sum(o["quantity"] for o in sent_old["historical_observations"]) == 9  # 200 and 1 days ago, not 400
    assert sent_old["metadata"]["history_days"] == 365
    assert len(sent_new["historical_observations"]) == 120  # all there is, since tracking started
    # an explicit shorter history is still honoured
    client.post("/api/v1/forecasts/generate", json={"resource_id": old["id"], "location_id": world["ward"],
                                                    "history_days": 90})
    assert len(calls[2][1]["historical_observations"]) == 90


@pytest.mark.parametrize(
    "handler, reason",
    [
        (lambda p, b: fake_forecast(p, b, request_id="other"), "request_id mismatch"),
        (lambda p, b: fake_forecast(p, b, forecast=[{"horizon_days": 7, "predicted_quantity": 1}]), "horizons"),
        (lambda p, b: fake_forecast(p, b, forecast=[{"horizon_days": h, "predicted_quantity": 5, "lower_bound": 9}
                                                    for h in (7, 14, 30)]), "Invalid forecast response"),
        (lambda p, b: httpx.Response(500, text="boom"), "HTTP 500"),
        (lambda p, b: httpx.Response(200, text="not json"), "non-JSON"),
    ],
)
def test_invalid_ml_responses_are_rejected_and_not_stored(client, world, http_ml, handler, reason):
    _, state = http_ml
    state["handler"] = handler
    med = create_medicine(client)
    r = client.post("/api/v1/forecasts/generate", json={"resource_id": med["id"]})
    assert r.status_code == 502
    assert reason in r.json()["detail"]
    assert client.get("/api/v1/forecasts").json() == []


def test_unreachable_ml_service_is_502(client, world):
    app.dependency_overrides[get_ml_client] = lambda: HttpMLClient("http://127.0.0.1:9", timeout=1)
    try:
        med = create_medicine(client)
        r = client.post("/api/v1/forecasts/generate", json={"resource_id": med["id"]})
        assert r.status_code == 502 and "unreachable" in r.json()["detail"]
    finally:
        app.dependency_overrides.pop(get_ml_client, None)


# ------------------------------------------------------------ optimization


def test_optimization_request_content_and_storage(client, world, db, http_ml):
    calls, state = http_ml
    med = create_medicine(client)
    history(db, med["id"], world["ward"], {2: 5, 1: 5}, start_days_ago=3)
    inventory_service.receive(db, ReceiptCreate(resource_id=med["id"], location_id=world["central"], quantity=50,
                                                batch_number="C1", expiry_date=TODAY + timedelta(days=90)))
    client.post("/api/v1/supplier-offers", json={"supplier_id": world["supplier"], "resource_id": med["id"],
                                                 "unit_price": "3.20", "lead_time_days": 4})

    def handler(path, body):
        if path == "/ml/forecast":
            return fake_forecast(path, body)
        return httpx.Response(200, json={
            "request_id": body["request_id"],
            "recommendations": [
                {"recommendation_type": "PURCHASE", "resource_id": med["id"], "destination_location_id": world["ward"],
                 "supplier_id": world["supplier"], "suggested_quantity": 30, "safety_stock": 10,
                 "order_by": TODAY.isoformat(), "reason": "test", "expected_impact": {"estimated_cost": 96}},
                {"recommendation_type": "TRANSFER", "resource_id": med["id"], "destination_location_id": world["ward"],
                 "source_location_id": world["central"], "suggested_quantity": 20},
            ],
            "alerts": [{"alert_type": "DEMAND_SPIKE", "severity": "MEDIUM", "resource_id": med["id"],
                        "location_id": world["ward"], "title": "Spike"}],
            "model": {"name": "OPT", "version": "1"},
            "generated_at": "2026-12-09T12:00:00Z",
        })

    state["handler"] = handler
    r = client.post("/api/v1/recommendations/generate", json={"resource_id": med["id"], "location_id": world["ward"]})
    assert r.status_code == 201, r.text
    assert [c[0] for c in calls] == ["/ml/forecast", "/ml/optimize"]  # forecast generated first
    sent = calls[1][1]
    assert sent["batches"][0]["batch_number"] == "B1" and sent["batches"][0]["expiry_date"]
    assert sent["other_locations"] == [{"location_id": world["central"], "name": "Central", "available_stock": 50}]
    assert sent["supplier_offers"][0]["unit_price"] == 3.2
    assert [p["horizon_days"] for p in sent["forecast"]["points"]] == [7, 14, 30]
    out = r.json()
    assert [x["status"] for x in out["recommendations"]] == ["PENDING", "PENDING"]
    assert out["alerts"][0]["alert_type"] == "DEMAND_SPIKE" and out["alerts"][0]["source"] == "ML"
    assert len(client.get("/api/v1/recommendations").json()) == 2
    # ML only proposes: nothing about stock or orders changed
    assert client.get("/api/v1/procurement").json() == []
    assert client.get(f"/api/v1/inventory/{med['id']}").json()["total_quantity"] == 1040


def test_invalid_optimization_is_rejected(client, world, db, http_ml):
    _, state = http_ml
    med = create_medicine(client)

    def handler(path, body):
        if path == "/ml/forecast":
            return fake_forecast(path, body)
        return httpx.Response(200, json={
            "request_id": body["request_id"],
            "recommendations": [{"recommendation_type": "TRANSFER", "resource_id": med["id"],
                                 "destination_location_id": world["ward"], "source_location_id": 999,
                                 "suggested_quantity": 1}],
            "model": {"name": "OPT", "version": "1"}, "generated_at": "2026-12-09T12:00:00Z"})

    state["handler"] = handler
    r = client.post("/api/v1/recommendations/generate", json={"resource_id": med["id"], "location_id": world["ward"]})
    assert r.status_code == 502 and "unknown location 999" in r.json()["detail"]
    assert client.get("/api/v1/recommendations").json() == []


def test_equipment_is_not_optimized(client, world, db):
    eq = create_equipment(client)
    history(db, eq["id"], world["ward"], {d: 2 for d in range(1, 10)}, start_days_ago=10, batch=None)
    r = client.post("/api/v1/recommendations/generate", json={"resource_id": eq["id"], "location_id": world["ward"]})
    assert r.status_code == 422 and "equipment" in r.json()["detail"]
