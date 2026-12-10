"""ML contract v2, optimization: policy, daily forecasts of recipient and donors, purchase without supplier (chosen
on acceptance), transfer batches, plan warnings and risks, recompute after a rejected transfer."""

import json
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import httpx
import pytest

from app.api.deps import get_ml_client
from app.core.config import get_settings
from app.integrations.http_ml_client import HttpMLClient
from app.integrations.mock_ml_client import MockMLClient
from app.main import app
from tests.helpers import create_medicine, receive, stock

API = "/api/v1"
TZ = ZoneInfo("Europe/Belgrade")


@pytest.fixture
def v2():
    s = get_settings()
    old = s.ml_schema_version
    s.ml_schema_version = "2.0"
    yield
    s.ml_schema_version = old


def consume(client, resource_id, location_id, qty, days_ago):
    r = client.post(f"{API}/inventory/consumption", json={
        "resource_id": resource_id, "location_id": location_id, "quantity": qty,
        "consumption_date": (datetime.now(TZ).date() - timedelta(days=days_ago)).isoformat()})
    assert r.status_code == 201, r.text


@pytest.fixture
def plan_world(client, world):
    """Ward A uses 10/day and holds 30; Central uses 1/day and holds 80 (a donor); policy HIGH, min 10, cover 7,
    lead 4 for both."""
    med = create_medicine(client)
    assert receive(client, med["id"], world["ward"], 100, batch="W1").status_code == 201
    assert receive(client, med["id"], world["central"], 87, batch="C1").status_code == 201
    for d in range(1, 8):
        consume(client, med["id"], world["ward"], 10, d)
        consume(client, med["id"], world["central"], 1, d)
    r = client.put(f"{API}/planning-policies", json={
        "resource_id": med["id"], "criticality": "HIGH", "minimum_required_stock": 10, "coverage_days": 7,
        "lead_time_days": 4, "lead_time_source": "INSTITUTION"})
    assert r.status_code == 200, r.text
    return med


def generate(client, med, world):
    r = client.post(f"{API}/recommendations/generate", json={"resource_id": med["id"], "location_id": world["ward"]})
    assert r.status_code == 201, r.text
    return r.json()


def by_type(result):
    return {r["recommendation_type"]: r for r in result["recommendations"]}


def test_mock_v2_plan_transfer_and_purchase(client, world, v2, plan_world):
    med = plan_world
    result = generate(client, med, world)
    assert result["schema_version"] == "2.0" and result["is_simulated"] is True
    recs = by_type(result)
    transfer, purchase = recs["TRANSFER"], recs["PURCHASE"]
    # need = 11 days x 10 + safety 20 - 30 on hand = 100; Central keeps 11 + its safety 10, gives 80 - 21 = 59
    assert transfer["source_location_id"] == world["central"] and transfer["suggested_quantity"] == 59
    [moved] = transfer["expected_impact"]["batches"]
    assert moved["quantity"] == 59 and transfer["expected_impact"]["donor_remains_safe"] is True
    assert purchase["supplier_id"] is None and purchase["suggested_quantity"] == 41
    assert result["plan"]["initial_risk"]["shortage_quantity"] > 0
    assert result["plan"]["final_risk"]["shortage_quantity"] < result["plan"]["initial_risk"]["shortage_quantity"]
    assert purchase["plan"]["initial_risk"] == result["plan"]["initial_risk"]
    assert any(a["alert_type"] == "PREDICTED_SHORTAGE" for a in result["alerts"])
    # The donor got its own forecast at the same cutoff; generating a plan changes no stock.
    central_run = client.get(f"{API}/forecasts/{med['id']}", params={"location_id": world["central"]}).json()
    assert central_run["latest_run"]["schema_version"] == "2.0"
    assert stock(client, med["id"], world["ward"]) == 30 and stock(client, med["id"], world["central"]) == 80


def test_purchase_supplier_chosen_on_acceptance(client, world, v2, plan_world):
    med = plan_world
    purchase = by_type(generate(client, med, world))["PURCHASE"]
    r = client.post(f"{API}/recommendations/{purchase['id']}/accept", json={})
    assert r.status_code == 422 and "Choose a supplier" in r.json()["detail"]
    assert client.post(f"{API}/supplier-offers", json={
        "supplier_id": world["supplier"], "resource_id": med["id"], "unit_price": 2.5, "lead_time_days": 6,
        "minimum_order_quantity": 10}).status_code == 201
    [option] = client.get(f"{API}/recommendations/{purchase['id']}/supplier-options").json()
    assert option["supplier_id"] == world["supplier"] and option["estimated_cost"] == 102.5
    assert option["fits_quantity"] is True and option["slower_than_plan"] is True
    r = client.post(f"{API}/recommendations/{purchase['id']}/accept", json={"supplier_id": world["supplier"]})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["purchase_order"]["supplier_id"] == world["supplier"]
    assert body["recommendation"]["supplier_id"] == world["supplier"]
    assert "longer than the planning lead time" in body["warnings"][0]


def test_quantity_of_supplierless_purchase_can_be_modified(client, world, v2, plan_world):
    purchase = by_type(generate(client, plan_world, world))["PURCHASE"]
    r = client.patch(f"{API}/recommendations/{purchase['id']}", json={"suggested_quantity": 50})
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "MODIFIED"


def test_rejected_transfer_flags_plan_and_recomputes_without_donor(client, world, v2, plan_world):
    med = plan_world
    first = by_type(generate(client, med, world))
    transfer, purchase = first["TRANSFER"], first["PURCHASE"]
    # Edit the purchase first so it survives the recompute (MODIFIED proposals are kept).
    assert client.patch(f"{API}/recommendations/{purchase['id']}", json={"suggested_quantity": 45}).status_code == 200
    r = client.post(f"{API}/recommendations/{transfer['id']}/reject", json={"note": "Central needs it"})
    assert r.status_code == 200, r.text
    kept = client.get(f"{API}/recommendations/{purchase['id']}").json()
    assert "was rejected" in kept["plan_warning"]
    # The background recompute ran without Central as a donor: one purchase for the whole need.
    open_recs = client.get(f"{API}/recommendations", params={"open_only": True}).json()
    newer = [x for x in open_recs if x["request_id"] != transfer["request_id"]]
    assert [x["recommendation_type"] for x in newer] == ["PURCHASE"] and newer[0]["suggested_quantity"] == 100


def test_rejected_purchase_flags_transfer_without_recompute(client, world, v2, plan_world):
    first = by_type(generate(client, plan_world, world))
    assert client.post(f"{API}/recommendations/{first['PURCHASE']['id']}/reject", json={}).status_code == 200
    transfer = client.get(f"{API}/recommendations/{first['TRANSFER']['id']}").json()
    assert transfer["status"] == "PENDING" and "was rejected" in transfer["plan_warning"]
    assert len(client.get(f"{API}/recommendations", params={"open_only": True}).json()) == 1


def test_no_policy_gives_empty_plan_with_warning(client, world, v2):
    med = create_medicine(client)
    assert receive(client, med["id"], world["ward"], 100, batch="W1").status_code == 201
    for d in range(1, 8):
        consume(client, med["id"], world["ward"], 10, d)
    result = generate(client, med, world)
    assert result["recommendations"] == []
    assert any("No complete planning policy" in w for w in result["warnings"])


# ------------------------------------------------------------ HTTP: contract enforcement


@pytest.fixture
def http_optimizer():
    """Real forecasts from the mock, optimize answered by a fake HTTP ML service."""
    state = {}

    class Split(MockMLClient):
        async def optimize(self, request):
            return await HttpMLClient("http://ml.test", transport=httpx.MockTransport(handler)).optimize(request)

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        state["sent"] = body
        return httpx.Response(200, json=state["respond"](body))

    app.dependency_overrides[get_ml_client] = lambda: Split()
    yield state
    app.dependency_overrides.pop(get_ml_client, None)


def answer(body, recs, metadata=None, version="2.0"):
    return {"schema_version": version, "request_id": body["request_id"], "recommendations": recs, "alerts": [],
            "model": {"name": "ml-optimizer", "version": "2.0", "is_simulated": False},
            "generated_at": "2026-12-10T06:00:00Z", "metadata": metadata if metadata is not None else {"warnings": []}}


def transfer_from(body, qty, batches):
    donor = body["other_locations"][0]
    return {"recommendation_type": "TRANSFER", "resource_id": body["resource"]["resource_id"],
            "destination_location_id": body["location"]["location_id"], "source_location_id": donor["location_id"],
            "suggested_quantity": qty, "expected_impact": {"batches": batches, "donor_remains_safe": True}}


def test_v2_request_carries_policy_and_donor_forecasts(client, world, v2, plan_world, http_optimizer):
    http_optimizer["respond"] = lambda b: answer(b, [], {"warnings": ["No feasible action: supplier too slow"]})
    result = generate(client, plan_world, world)
    sent = http_optimizer["sent"]
    assert sent["schema_version"] == "2.0" and sent["supplier_offers"] == []
    assert sent["planning_policy"]["criticality"] == "HIGH" and sent["inventory"]["lead_time_days"] == 4
    assert len(sent["forecast"]["daily_forecast"]) == 30 and sent["forecast"]["calibration"]["safety_stock"] == 20
    [donor] = sent["other_locations"]
    assert donor["location_id"] == world["central"] and donor["forecast_date"] == sent["forecast"]["forecast_date"]
    assert donor["safety_stock"] == 10 and donor["batches"][0]["available_quantity"] == 80
    # Empty plan with a warning is a valid result: stored and shown.
    assert result["recommendations"] == [] and result["warnings"] == ["No feasible action: supplier too slow"]


@pytest.mark.parametrize("respond, reason", [
    (lambda b: answer(b, [{"recommendation_type": "PURCHASE", "resource_id": b["resource"]["resource_id"],
                           "destination_location_id": b["location"]["location_id"], "supplier_id": 1,
                           "suggested_quantity": 5}]), "supplier_id null"),
    (lambda b: answer(b, [transfer_from(b, 10, [])]), "does not name its batches"),
    (lambda b: answer(b, [transfer_from(b, 10, [{"batch_id": 999, "quantity": 10}])]), "does not hold"),
    (lambda b: answer(b, [transfer_from(b, 10, [{"batch_id": b["other_locations"][0]["batches"][0]["batch_id"],
                                                 "quantity": 9}])]), "do not add up"),
    (lambda b: answer(b, [], {"warnings": "not a list"}), "metadata"),
    (lambda b: answer(b, [], version="1.0"), "schema_version"),
])
def test_v2_contract_violations_are_rejected(client, world, v2, plan_world, http_optimizer, respond, reason):
    http_optimizer["respond"] = respond
    before = client.get(f"{API}/recommendations").json()  # saving the policy already recalculated with the mock
    r = client.post(f"{API}/recommendations/generate", json={"resource_id": plan_world["id"],
                                                             "location_id": world["ward"]})
    assert r.status_code == 502 and reason in r.json()["detail"], r.text
    assert client.get(f"{API}/recommendations").json() == before


def test_v1_purchase_without_supplier_is_rejected(client, world, plan_world, http_optimizer):
    http_optimizer["respond"] = lambda b: answer(b, [{
        "recommendation_type": "PURCHASE", "resource_id": b["resource"]["resource_id"],
        "destination_location_id": b["location"]["location_id"], "suggested_quantity": 5}], {}, version="1.0")
    r = client.post(f"{API}/recommendations/generate", json={"resource_id": plan_world["id"],
                                                             "location_id": world["ward"]})
    assert r.status_code == 502 and "needs supplier_id" in r.json()["detail"]
    assert "planning_policy" not in http_optimizer["sent"]


def test_v2_donor_stock_adds_up_to_its_batches_with_an_expired_one(client, db, world, v2, plan_world, http_optimizer):
    """Donor batches include expired ones (the contract), so its available_stock must too: the ML side checks it."""
    from app.models import Batch

    assert receive(client, plan_world["id"], world["central"], 20, batch="C-OLD").status_code == 201
    old = db.query(Batch).filter(Batch.batch_number == "C-OLD").one()
    old.expiry_date = datetime.now(TZ).date() - timedelta(days=3)
    db.commit()
    http_optimizer["respond"] = lambda b: answer(b, [])
    generate(client, plan_world, world)
    [donor] = http_optimizer["sent"]["other_locations"]
    assert donor["available_stock"] == sum(b["available_quantity"] for b in donor["batches"]) == 100
