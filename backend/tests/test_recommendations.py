"""Alerts and recommendations: rules, ML alerts, accept / modify / reject, supersede."""

from datetime import datetime, timedelta, timezone

import pytest

from app.integrations.ml_client import MLClient, get_ml_client
from app.integrations.mock_ml_client import MockMLClient
from app.main import app
from app.schemas.ml import ModelInfo, OptimizationResponse
from tests.helpers import TODAY, create_equipment, create_medicine, receive, stock


class StubML(MLClient):
    """Real forecast from the mock; optimization returns whatever the test sets."""

    is_simulated = False

    def __init__(self):
        self.proposals: list[dict] = []
        self.alerts: list[dict] = []

    async def forecast(self, request):
        return await MockMLClient().forecast(request)

    async def optimize(self, request):
        return OptimizationResponse(
            request_id=request.request_id,
            recommendations=self.proposals,
            alerts=self.alerts,
            model=ModelInfo(name="STUB", version="1"),
            generated_at=datetime.now(timezone.utc),
        )


@pytest.fixture
def stub_ml():
    stub = StubML()
    app.dependency_overrides[get_ml_client] = lambda: stub
    yield stub
    app.dependency_overrides.pop(get_ml_client, None)


@pytest.fixture
def setup(client, world):
    med = create_medicine(client)
    client.post("/api/v1/supplier-offers", json={"supplier_id": world["supplier"], "resource_id": med["id"],
                                                 "unit_price": "5.00", "lead_time_days": 3,
                                                 "minimum_order_quantity": 10, "available_quantity": 500})
    receive(client, med["id"], world["central"], 100, batch="C1")
    receive(client, med["id"], world["ward"], 4, batch="W1")
    return med


def purchase(med, world, qty=50, **kw):
    return {"recommendation_type": "PURCHASE", "resource_id": med["id"], "destination_location_id": world["ward"],
            "supplier_id": world["supplier"], "suggested_quantity": qty, "safety_stock": 10,
            "order_by": TODAY.isoformat(), "reason": "test", **kw}


def transfer(med, world, qty=30):
    return {"recommendation_type": "TRANSFER", "resource_id": med["id"], "destination_location_id": world["ward"],
            "source_location_id": world["central"], "suggested_quantity": qty, "safety_stock": 10}


def generate(client, med, world):
    r = client.post("/api/v1/recommendations/generate", json={"resource_id": med["id"], "location_id": world["ward"]})
    assert r.status_code == 201, r.text
    return r.json()["recommendations"]


# ------------------------------------------------------------- purchase flow


def test_accept_purchase_creates_order_but_not_stock(client, world, setup, stub_ml):
    med = setup
    stub_ml.proposals = [purchase(med, world)]
    rec = generate(client, med, world)[0]
    r = client.post(f"/api/v1/recommendations/{rec['id']}/accept", json={"note": "ok"})
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["recommendation"]["status"] == "ACCEPTED"
    po = out["purchase_order"]
    assert po["recommendation_id"] == rec["id"] and po["status"] == "ORDERED"
    item = po["items"][0]
    assert (item["quantity"], item["unit_price"], item["destination_location_id"]) == (50, 5.0, world["ward"])
    delivery = item["deliveries"][0]
    assert delivery["expected_date"] == (TODAY + timedelta(days=3)).isoformat()
    assert stock(client, med["id"], world["ward"]) == 4  # unchanged until receipt
    assert client.get(f"/api/v1/recommendations/{rec['id']}").json()["purchase_order_id"] == po["id"]

    assert client.post(f"/api/v1/recommendations/{rec['id']}/accept").status_code == 409  # no second PO
    assert len(client.get("/api/v1/procurement").json()) == 1

    client.post(f"/api/v1/deliveries/{delivery['id']}/receive",
                json={"batch_number": "NEW", "expiry_date": (TODAY + timedelta(days=300)).isoformat()})
    assert stock(client, med["id"], world["ward"]) == 54
    assert client.get(f"/api/v1/recommendations/{rec['id']}").json()["status"] == "COMPLETED"


def test_modify_validates_and_keeps_original(client, world, setup, stub_ml):
    med = setup
    stub_ml.proposals = [purchase(med, world, qty=50)]
    rec = generate(client, med, world)[0]
    url = f"/api/v1/recommendations/{rec['id']}"
    assert client.patch(url, json={"suggested_quantity": 5}).status_code == 422  # below MOQ 10
    assert client.patch(url, json={"suggested_quantity": 600}).status_code == 422  # above offer availability
    assert client.patch(url, json={"source_location_id": world["central"]}).status_code == 422
    other = client.post("/api/v1/suppliers", json={"name": "No offer"}).json()
    assert client.patch(url, json={"supplier_id": other["id"]}).status_code == 422
    assert client.patch(url, json={"destination_location_id": 999}).status_code == 404
    assert client.get(url).json()["status"] == "PENDING"  # failed edits changed nothing

    r = client.patch(url, json={"suggested_quantity": 80, "decision_note": "bigger order"})
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "MODIFIED" and body["suggested_quantity"] == 80
    assert body["original_values"]["suggested_quantity"] == 50
    client.patch(url, json={"suggested_quantity": 90})
    assert client.get(url).json()["original_values"]["suggested_quantity"] == 50  # first values kept
    po = client.post(f"{url}/accept").json()["purchase_order"]
    assert po["items"][0]["quantity"] == 90


def test_reject(client, world, setup, stub_ml):
    med = setup
    stub_ml.proposals = [purchase(med, world)]
    rec = generate(client, med, world)[0]
    r = client.post(f"/api/v1/recommendations/{rec['id']}/reject", json={"note": "not needed"})
    assert r.status_code == 200 and r.json()["status"] == "REJECTED" and r.json()["decision_note"] == "not needed"
    assert client.post(f"/api/v1/recommendations/{rec['id']}/accept").status_code == 409
    assert client.patch(f"/api/v1/recommendations/{rec['id']}", json={"suggested_quantity": 20}).status_code == 409
    assert client.get("/api/v1/procurement").json() == []


# ------------------------------------------------------------- transfer flow


def test_transfer_recommendation_flow(client, world, setup, stub_ml):
    med = setup
    stub_ml.proposals = [transfer(med, world, qty=30)]
    rec = generate(client, med, world)[0]
    tr = {"resource_id": med["id"], "from_location_id": world["central"], "to_location_id": world["ward"],
          "quantity": 30, "recommendation_id": rec["id"]}
    assert client.post("/api/v1/inventory/transfers", json=tr).status_code == 409  # not accepted yet

    r = client.post(f"/api/v1/recommendations/{rec['id']}/accept")
    assert r.status_code == 200 and r.json()["purchase_order"] is None
    assert r.json()["recommendation"]["status"] == "ACCEPTED"
    assert stock(client, med["id"], world["ward"]) == 4  # accepting does not move stock

    wrong = {**tr, "to_location_id": world["ward_b"]}
    assert client.post("/api/v1/inventory/transfers", json=wrong).status_code == 422
    r = client.post("/api/v1/inventory/transfers", json=tr)
    assert r.status_code == 201, r.text
    assert {m["reference_type"] for m in r.json()["movements"]} == {"RECOMMENDATION"}
    assert stock(client, med["id"], world["ward"]) == 34
    assert client.get(f"/api/v1/recommendations/{rec['id']}").json()["status"] == "COMPLETED"
    assert client.post("/api/v1/inventory/transfers", json=tr).status_code == 409  # already completed


def test_accepting_transfer_checks_source_stock(client, world, setup, stub_ml):
    med = setup
    stub_ml.proposals = [transfer(med, world, qty=500)]
    rec = generate(client, med, world)[0]
    r = client.post(f"/api/v1/recommendations/{rec['id']}/accept")
    assert r.status_code == 409 and "only 100" in r.json()["detail"]
    url = f"/api/v1/recommendations/{rec['id']}"
    assert client.patch(url, json={"source_location_id": world["ward"]}).status_code == 422  # same as destination
    client.patch(url, json={"suggested_quantity": 60})
    assert client.post(f"{url}/accept").status_code == 200


# ----------------------------------------------------------------- supersede


def test_new_run_supersedes_pending_but_keeps_modified(client, world, setup, stub_ml):
    med = setup
    stub_ml.proposals = [purchase(med, world, qty=20), transfer(med, world, qty=10), purchase(med, world, qty=30)]
    first = generate(client, med, world)
    accepted, modified, pending = first
    client.post(f"/api/v1/recommendations/{accepted['id']}/accept")
    client.patch(f"/api/v1/recommendations/{modified['id']}", json={"suggested_quantity": 12})

    stub_ml.proposals = [purchase(med, world, qty=40)]
    second = generate(client, med, world)

    def get(rec_id):
        return client.get(f"/api/v1/recommendations/{rec_id}").json()

    assert get(accepted["id"])["status"] == "ACCEPTED"  # decided ones are kept
    assert get(modified["id"])["status"] == "MODIFIED"  # a person's edit survives the new run
    assert get(pending["id"])["status"] == "SUPERSEDED"
    assert get(second[0]["id"])["status"] == "PENDING"
    for verb in ("accept", "reject"):
        assert client.post(f"/api/v1/recommendations/{pending['id']}/{verb}").status_code == 409
    assert client.patch(f"/api/v1/recommendations/{pending['id']}", json={"suggested_quantity": 15}).status_code == 409

    # Each shows the other as an alternative from another run.
    alt_old = get(modified["id"])["alternatives"]
    alt_new = get(second[0]["id"])["alternatives"]
    assert [(a["id"], a["is_newer"]) for a in alt_old] == [(second[0]["id"], True)]
    assert [(a["id"], a["is_newer"], a["status"]) for a in alt_new] == [(modified["id"], False, "MODIFIED")]
    assert get(accepted["id"])["alternatives"] == []  # decided: nothing to choose

    listed = {r["id"] for r in client.get("/api/v1/recommendations").json()}
    assert listed == {accepted["id"], modified["id"], second[0]["id"]}
    dash = client.get("/api/v1/dashboard/summary").json()
    assert dash["pending_purchase_recommendations"] == 1 and dash["pending_transfer_recommendations"] == 1

    # A third run keeps the modified one and replaces only the pending one.
    stub_ml.proposals = [purchase(med, world, qty=45)]
    third = generate(client, med, world)
    assert get(second[0]["id"])["status"] == "SUPERSEDED" and get(modified["id"])["status"] == "MODIFIED"

    # Accepting the edited one settles the newer alternative in the same transaction.
    assert client.post(f"/api/v1/recommendations/{modified['id']}/accept").status_code == 200
    newest = get(third[0]["id"])
    assert newest["status"] == "SUPERSEDED" and f"#{modified['id']}" in newest["decision_note"]
    assert {r["id"] for r in client.get("/api/v1/recommendations", params={"open_only": True}).json()} == set()


def test_accepting_newer_proposal_supersedes_edited_one_but_not_same_run(client, world, setup, stub_ml):
    med = setup
    stub_ml.proposals = [purchase(med, world, qty=20)]
    old = generate(client, med, world)[0]
    client.patch(f"/api/v1/recommendations/{old['id']}", json={"suggested_quantity": 25})
    stub_ml.proposals = [transfer(med, world, qty=10), purchase(med, world, qty=30)]
    new_transfer, new_purchase = generate(client, med, world)

    assert client.post(f"/api/v1/recommendations/{new_purchase['id']}/accept").status_code == 200
    status = lambda rid: client.get(f"/api/v1/recommendations/{rid}").json()["status"]  # noqa: E731
    assert status(old["id"]) == "SUPERSEDED"  # the alternative from another run
    assert status(new_transfer["id"]) == "PENDING"  # same run: complements the purchase, stays


def test_other_locations_are_not_superseded(client, world, setup, stub_ml):
    med = setup
    stub_ml.proposals = [purchase(med, world)]
    ward_rec = generate(client, med, world)[0]
    stub_ml.proposals = [{**purchase(med, world), "destination_location_id": world["central"]}]
    r = client.post("/api/v1/recommendations/generate", json={"resource_id": med["id"],
                                                               "location_id": world["central"]})
    assert r.status_code == 201
    assert client.get(f"/api/v1/recommendations/{ward_rec['id']}").json()["status"] == "PENDING"


# -------------------------------------------------------------------- alerts


def test_rule_alerts_raise_and_auto_resolve(client, world, setup, stub_ml):
    med = setup
    eq = create_equipment(client)
    receive(client, med["id"], world["ward_b"], 5, batch="SOON", expiry_days=5)
    d = client.post("/api/v1/deliveries", json={
        "supplier_id": world["supplier"], "resource_id": eq["id"], "destination_location_id": world["ward"],
        "quantity": 2, "expected_date": (TODAY - timedelta(days=2)).isoformat()}).json()
    stub_ml.proposals = [purchase(med, world)]  # safety stock 10 > ward stock 4
    generate(client, med, world)

    alerts = {a["alert_type"]: a for a in client.get("/api/v1/alerts", params={"unresolved_only": True}).json()}
    assert set(alerts) == {"EXPIRING_SOON", "SUPPLIER_DELAY", "LOW_STOCK"}
    assert alerts["EXPIRING_SOON"]["severity"] == "HIGH"
    assert alerts["LOW_STOCK"]["location_id"] == world["ward"]
    assert all(a["source"] == "RULE" for a in alerts.values())

    # evaluation is idempotent: no duplicates
    r = client.post("/api/v1/alerts/evaluate").json()
    assert r["created"] == 0 and r["open_total"] == 3

    # conditions disappear -> alerts auto-resolve
    client.post(f"/api/v1/deliveries/{d['id']}/receive", json={})
    client.post("/api/v1/inventory/transfers", json={"resource_id": med["id"], "from_location_id": world["central"],
                                                     "to_location_id": world["ward"], "quantity": 20})
    open_types = {a["alert_type"] for a in client.get("/api/v1/alerts", params={"unresolved_only": True}).json()}
    assert open_types == {"EXPIRING_SOON"}
    resolved = client.get("/api/v1/alerts", params={"status": "RESOLVED"}).json()
    assert {a["alert_type"] for a in resolved} == {"SUPPLIER_DELAY", "LOW_STOCK"}
    assert all(a["resolved_at"] for a in resolved)


def test_alert_status_transitions(client, world, setup):
    med = setup
    receive(client, med["id"], world["ward_b"], 5, batch="OLD", expiry_days=-1)
    alert = client.get("/api/v1/alerts").json()[0]
    assert alert["severity"] == "CRITICAL" and alert["status"] == "OPEN"
    url = f"/api/v1/alerts/{alert['id']}"
    assert client.patch(url, json={"status": "ACKNOWLEDGED"}).json()["status"] == "ACKNOWLEDGED"
    # Unacknowledge: back to OPEN, then acknowledge again.
    assert client.patch(url, json={"status": "OPEN"}).json()["status"] == "OPEN"
    assert client.patch(url, json={"status": "ACKNOWLEDGED"}).json()["status"] == "ACKNOWLEDGED"
    r = client.patch(url, json={"status": "RESOLVED"})
    assert r.json()["status"] == "RESOLVED" and r.json()["resolved_at"]
    assert client.patch(url, json={"status": "ACKNOWLEDGED"}).status_code == 409
    assert client.patch(url, json={"status": "OPEN"}).status_code == 409  # RESOLVED is final
    assert client.patch("/api/v1/alerts/999", json={"status": "RESOLVED"}).status_code == 404


def test_ml_alerts_are_stored_once(client, world, setup, stub_ml):
    med = setup
    stub_ml.alerts = [{"alert_type": "PREDICTED_SHORTAGE", "severity": "HIGH", "resource_id": med["id"],
                       "location_id": world["ward"], "title": "Shortage soon"}]
    generate(client, med, world)
    stub_ml.alerts[0]["title"] = "Shortage in 3 days"
    generate(client, med, world)
    ml_alerts = [a for a in client.get("/api/v1/alerts").json() if a["source"] == "ML"]
    assert len(ml_alerts) == 1 and ml_alerts[0]["title"] == "Shortage in 3 days"
    assert ml_alerts[0]["is_simulated"] is True  # built on a mock (simulated) forecast
    risks = client.get("/api/v1/dashboard/summary").json()["shortage_risks"]
    assert [r["alert_id"] for r in risks] == [ml_alerts[0]["id"]]


def test_alerts_and_recommendations_are_linked_by_resource_and_location(client, world, stub_ml, setup):
    med = setup
    stub_ml.proposals = [purchase(med, world, qty=60)]
    stub_ml.alerts = [{"alert_type": "PREDICTED_SHORTAGE", "severity": "HIGH", "resource_id": med["id"],
                       "location_id": world["ward"], "title": "Shortage soon"}]
    r = client.post("/api/v1/recommendations/generate", json={"resource_id": med["id"], "location_id": world["ward"]})
    assert r.status_code == 201, r.text
    body = r.json()
    rec, alert = body["recommendations"][0], body["alerts"][0]
    assert [a["id"] for a in rec["related_alerts"]] == [alert["id"]]
    assert [s["id"] for s in alert["suggested_actions"]] == [rec["id"]]
    assert alert["suggested_actions"][0]["recommendation_type"] == "PURCHASE"
    assert alert["suggested_actions"][0]["suggested_quantity"] == 60

    # Same links on the lists and the single reads.
    listed = {a["id"]: a for a in client.get("/api/v1/alerts").json()}
    assert [s["id"] for s in listed[alert["id"]]["suggested_actions"]] == [rec["id"]]
    # Rule alerts for the same place link too (rules run after every change: here LOW_STOCK at the ward).
    related = client.get(f"/api/v1/recommendations/{rec['id']}").json()["related_alerts"]
    assert alert["id"] in [a["id"] for a in related]
    assert {a["alert_type"] for a in related} == {"PREDICTED_SHORTAGE", "LOW_STOCK"}
    low = next(a for a in related if a["alert_type"] == "LOW_STOCK")
    assert [s["id"] for s in listed[low["id"]]["suggested_actions"]] == [rec["id"]]
    # Other locations' alerts are not linked.
    for a in listed.values():
        if a["location_id"] != world["ward"]:
            assert all(s["id"] != rec["id"] for s in a["suggested_actions"])

    # Rejecting the proposal removes the suggested action; resolving the alert removes the related alert.
    assert client.post(f"/api/v1/recommendations/{rec['id']}/reject", json={"note": "no"}).status_code == 200
    again = {a["id"]: a for a in client.get("/api/v1/alerts").json()}
    assert again[alert["id"]]["suggested_actions"] == []
    stub_ml.proposals = [purchase(med, world, qty=70)]
    rec2 = generate(client, med, world)[0]
    assert alert["id"] in [a["id"] for a in rec2["related_alerts"]]
    resolved = client.patch(f"/api/v1/alerts/{alert['id']}", json={"status": "RESOLVED"})
    assert resolved.status_code == 200 and resolved.json()["suggested_actions"] == []
    after = client.get(f"/api/v1/recommendations/{rec2['id']}").json()["related_alerts"]
    assert alert["id"] not in [a["id"] for a in after]


def test_ml_alert_follows_the_latest_run_that_raised_it(db, world, setup):
    """An alert first raised by a mock run and then confirmed by a real ML run is no longer marked simulated."""
    from app.models.enums import AlertSeverity, AlertType
    from app.schemas.ml import AlertProposal
    from app.services import alert_service

    med = setup
    proposal = AlertProposal(alert_type=AlertType.PREDICTED_SHORTAGE, severity=AlertSeverity.HIGH,
                             resource_id=med["id"], location_id=world["ward"], title="Shortage soon")
    [mock_alert] = alert_service.add_ml_alerts(db, [proposal], is_simulated=True)
    db.commit()
    [real_alert] = alert_service.add_ml_alerts(db, [proposal], is_simulated=False)
    db.commit()
    assert real_alert.id == mock_alert.id and real_alert.is_simulated is False
