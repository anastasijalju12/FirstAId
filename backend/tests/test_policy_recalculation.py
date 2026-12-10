"""The planning policy drives the (1.0) mock's plan, and saving or removing a policy recalculates the affected
resource/location pairs in the background."""

import asyncio

from app.integrations.mock_ml_client import MockMLClient
from app.schemas.ml import OptimizationRequest
from tests.helpers import create_medicine, receive
from tests.test_ml_v2_optimize import API, consume


def _setup(client, world):
    med = create_medicine(client)
    assert receive(client, med["id"], world["ward"], 100, batch="W1").status_code == 201
    for d in range(1, 8):
        consume(client, med["id"], world["ward"], 10, d)
    r = client.post(f"{API}/supplier-offers", json={"supplier_id": world["supplier"], "resource_id": med["id"],
                                                    "unit_price": "3.20", "lead_time_days": 2})
    assert r.status_code == 201, r.text
    return med


def _pending(client, med, location_id):
    return [r for r in client.get(f"{API}/recommendations").json()
            if r["resource_id"] == med["id"] and r["destination_location_id"] == location_id
            and r["status"] == "PENDING"]


def _purchase(client, med, location_id):
    purchases = [r for r in _pending(client, med, location_id) if r["recommendation_type"] == "PURCHASE"]
    assert len(purchases) == 1, purchases
    return purchases[0]


def test_saving_a_policy_recalculates_with_its_values(client, world):
    med = _setup(client, world)
    r = client.post(f"{API}/recommendations/generate", json={"resource_id": med["id"], "location_id": world["ward"]})
    assert r.status_code == 201, r.text
    before = _purchase(client, med, world["ward"])
    assert "No complete planning policy" in before["reason"]

    r = client.put(f"{API}/planning-policies", json={
        "resource_id": med["id"], "criticality": "HIGH", "minimum_required_stock": 10, "coverage_days": 7,
        "lead_time_days": 3, "lead_time_source": "HISTORICAL_ESTIMATE"})
    assert r.status_code == 200 and r.headers["X-Recalculating-Pairs"] == "1", r.text
    r = client.put(f"{API}/planning-policies", json={
        "resource_id": med["id"], "location_id": world["ward"], "minimum_required_stock": 999})
    assert r.status_code == 200 and r.headers["X-Recalculating-Pairs"] == "1", r.text

    after = _purchase(client, med, world["ward"])
    assert "minimum stock 999" in after["reason"] and "lead time 3 days" in after["reason"]
    assert after["safety_stock"] == 999
    # ~10/day over 3 + 7 days + 999 minimum - 30 usable: about 1069
    assert after["suggested_quantity"] >= 999 + 10 * 10 - 30 - 5, after
    assert after["is_simulated"] is True
    assert before["id"] not in {x["id"] for x in _pending(client, med, world["ward"])}  # superseded

    # Removing the override recalculates again, back to the resource default (minimum 10).
    override = [p for p in client.get(f"{API}/planning-policies").json() if p["location_id"] == world["ward"]][0]
    r = client.delete(f"{API}/planning-policies/{override['id']}")
    assert r.status_code == 204 and r.headers["X-Recalculating-Pairs"] == "1"
    back = _purchase(client, med, world["ward"])
    assert "minimum stock 10," in back["reason"] and back["suggested_quantity"] < 999


def test_a_resource_default_recalculates_every_planned_location(client, world):
    med = _setup(client, world)
    assert receive(client, med["id"], world["central"], 50, batch="C1").status_code == 201
    r = client.put(f"{API}/planning-policies", json={
        "resource_id": med["id"], "criticality": "LOW", "minimum_required_stock": 5, "coverage_days": 5,
        "lead_time_days": 2, "lead_time_source": "INSTITUTION"})
    assert r.headers["X-Recalculating-Pairs"] == "2"
    r = client.put(f"{API}/planning-policies", json={
        "resource_id": med["id"], "location_id": world["central"], "coverage_days": 10})
    assert r.headers["X-Recalculating-Pairs"] == "1"  # an override touches its own location only


def test_the_policy_is_used_in_process_but_never_sent_in_1_0():
    """1.0 wire format is unchanged; the mock still sees the policy (planning_lead_time_days is internal)."""
    from tests.test_ml_contract import doc_examples

    body = doc_examples()[6]  # the 2.0 optimization request example
    req = OptimizationRequest.model_validate({**body, "schema_version": "1.0", "planning_lead_time_days": 4})
    wire = req.to_wire()
    assert "planning_policy" not in wire and "planning_lead_time_days" not in wire
    assert "planning_lead_time_days" not in req.model_dump(mode="json")
    plan = asyncio.run(MockMLClient().optimize(req))
    assert plan.recommendations
    assert all("minimum stock 10," in p.reason for p in plan.recommendations), plan.recommendations


def test_1_0_mock_never_takes_from_a_location_holding_less():
    from tests.test_ml_contract import doc_examples

    body = doc_examples()[6]
    body = {**body, "schema_version": "1.0", "planning_lead_time_days": 4,
            "other_locations": [{**o, "available_stock": 30} for o in body["other_locations"]]}
    plan = asyncio.run(MockMLClient().optimize(OptimizationRequest.model_validate(body)))
    assert not [p for p in plan.recommendations if p.recommendation_type.value == "TRANSFER"]
