"""Section 13 acceptance scenario, end to end through the REST API with the real MockMLClient.

The only data not created through the API is the organization: the spec defines no endpoint for it
(organizations are master data, created by the seed). Everything else - locations, resources,
suppliers, offers, stock operations, ML calls, decisions and receipts - goes through HTTP, with no
manual database edits. A recording subclass of the mock captures what the backend sends to the ML
component so the prepared history can be checked.
"""

from datetime import timedelta

import pytest

from app.integrations.ml_client import get_ml_client
from app.integrations.mock_ml_client import MockMLClient
from app.models import Organization
from app.services import inventory_service
from tests.helpers import TODAY

API = "/api/v1"


class RecordingMock(MockMLClient):
    def __init__(self):
        self.forecast_requests = []
        self.optimization_requests = []

    async def forecast(self, request):
        self.forecast_requests.append(request)
        return await super().forecast(request)

    async def optimize(self, request):
        self.optimization_requests.append(request)
        return await super().optimize(request)


@pytest.fixture
def ml(client):
    from app.main import app

    mock = RecordingMock()
    app.dependency_overrides[get_ml_client] = lambda: mock
    yield mock
    app.dependency_overrides.pop(get_ml_client, None)


@pytest.fixture
def locations(db, client):
    org = Organization(name="Acceptance Hospital", organization_type="HOSPITAL")
    db.add(org)
    db.commit()
    ids = {}
    for key, name, kind in [("central", "Central Pharmacy", "CENTRAL_WAREHOUSE"), ("ward", "Ward A", "WARD")]:
        r = client.post(f"{API}/locations", json={"organization_id": org.id, "name": name, "location_type": kind})
        assert r.status_code == 201, r.text
        ids[key] = r.json()["id"]
    return ids


def ok(r, code=200):
    assert r.status_code == code, f"{r.status_code}: {r.text}"
    return r.json()


def balances(client, resource_id, location_id):
    return ok(client.get(f"{API}/inventory/{resource_id}", params={"location_id": location_id}))


def movements(client, resource_id):
    return ok(client.get(f"{API}/inventory/movements", params={"resource_id": resource_id}))


def assert_ledger_consistent(db):
    db.expire_all()
    assert inventory_service.ledger_mismatches(db) == []


def run_scenario(client, db, ml, locations, *, resource_body, batched: bool):
    ward = locations["ward"]

    # 1. Create the resource.
    resource = ok(client.post(f"{API}/resources", json=resource_body), 201)
    rid = resource["id"]

    # 2. Create a supplier and 3. add its offer.
    supplier = ok(client.post(f"{API}/suppliers", json={"name": f"Supplier for {resource['code']}", "tax_id": resource["code"]}), 201)
    offer = ok(client.post(f"{API}/supplier-offers", json={
        "supplier_id": supplier["id"], "resource_id": rid, "unit_price": "12.50",
        "lead_time_days": 5, "minimum_order_quantity": 10, "available_quantity": 5000,
    }), 201)
    assert offer["is_current"] is True

    # 4. Record a receipt -> batch created (medicines only), balance updated, movement logged.
    receipt = {"resource_id": rid, "location_id": ward, "quantity": 100, "supplier_id": supplier["id"],
               "unit_cost": "12.00", "document_number": f"DN-{resource['code']}-1"}
    if batched:
        receipt |= {"batch_number": "LOT-A", "expiry_date": (TODAY + timedelta(days=400)).isoformat()}
    else:
        # Equipment is tracked by quantity: batch fields are refused.
        bad = client.post(f"{API}/inventory/receipts", json=receipt | {"batch_number": "X", "expiry_date": TODAY.isoformat()})
        assert bad.status_code == 422, bad.text
    result = ok(client.post(f"{API}/inventory/receipts", json=receipt), 201)
    assert [m["movement_type"] for m in result["movements"]] == ["RECEIPT"]
    stock = balances(client, rid, ward)
    assert stock["total_quantity"] == 100
    [bal] = stock["balances"]
    assert (bal["batch_number"] == "LOT-A") if batched else (bal["batch_id"] is None)

    # 5. Record consumption -> balance and history updated. It is recorded for yesterday: the ML only gets
    #    completed days (the planning cutoff is the last completed day).
    yesterday = (TODAY - timedelta(days=1)).isoformat()
    ok(client.post(f"{API}/inventory/consumption", json={"resource_id": rid, "location_id": ward, "quantity": 60,
                                                        "consumption_date": yesterday}), 201)
    assert balances(client, rid, ward)["total_quantity"] == 40
    history = movements(client, rid)
    assert sorted((m["movement_type"], m["quantity"]) for m in history) == [("CONSUMPTION", -60), ("RECEIPT", 100)]
    assert_ledger_consistent(db)

    if not batched:
        # 6. Reusable equipment is not planned by the ML component: no forecast, no recommendation.
        for path, body in (("forecasts/generate", {"resource_id": rid, "location_id": ward}),
                           ("recommendations/generate", {"resource_id": rid, "location_id": ward})):
            r = client.post(f"{API}/{path}", json=body)
            assert r.status_code == 422 and "equipment" in r.text, r.text
        return resource, supplier, None

    # 6. Backend prepares history for ML -> mock returns 7/14/30 -> backend stores it.
    gen = ok(client.post(f"{API}/forecasts/generate", json={"resource_id": rid, "location_id": ward}), 201)
    sent = ml.forecast_requests[-1]
    assert sent.series.resource_id == rid and sent.location_id == ward
    assert sent.forecast_horizons == [7, 14, 30]
    assert [(o.date, o.quantity) for o in sent.historical_observations] == [(TODAY - timedelta(days=1), 60.0)]
    assert sent.metadata["as_of_date"] == yesterday
    assert [p["horizon_days"] for p in gen["run"]["points"]] == [7, 14, 30]
    assert gen["run"]["is_simulated"] is True
    stored = ok(client.get(f"{API}/forecasts/{rid}", params={"location_id": ward}))
    assert stored["latest_run"]["request_id"] == gen["run"]["request_id"]
    assert [p["predicted_quantity"] for p in stored["latest_run"]["points"]] == [420.0, 840.0, 1800.0]

    # 7. Optimization mock returns a purchase suggestion -> backend stores it.
    opt = ok(client.post(f"{API}/recommendations/generate", json={"resource_id": rid, "location_id": ward}), 201)
    sent_opt = ml.optimization_requests[-1]
    assert sent_opt.inventory.available_stock == 40
    assert [o.supplier_id for o in sent_opt.supplier_offers] == [supplier["id"]]
    assert (len(sent_opt.batches) == 1) if batched else (sent_opt.batches == [])
    [rec] = opt["recommendations"]
    assert rec["recommendation_type"] == "PURCHASE" and rec["supplier_id"] == supplier["id"]
    assert rec["status"] == "PENDING" and rec["is_simulated"] is True
    assert ok(client.get(f"{API}/recommendations/{rec['id']}"))["suggested_quantity"] == rec["suggested_quantity"]

    # 8. The user sees it on the dashboard.
    dash = ok(client.get(f"{API}/dashboard/summary"))
    assert rec["id"] in [r["id"] for r in dash["pending_recommendations"]]
    assert dash["pending_purchase_recommendations"] >= 1
    return resource, supplier, rec


def accept_and_receive(client, db, locations, resource, rec, *, quantity, batched: bool):
    ward = locations["ward"]
    rid = resource["id"]
    before = balances(client, rid, ward)["total_quantity"]

    # Accepting creates a purchase order and an expected delivery ...
    accepted = ok(client.post(f"{API}/recommendations/{rec['id']}/accept", json={"note": "approved"}))
    assert accepted["recommendation"]["status"] == "ACCEPTED"
    po = accepted["purchase_order"]
    assert po["status"] == "ORDERED" and po["recommendation_id"] == rec["id"]
    [item] = po["items"]
    assert item["quantity"] == quantity and item["destination_location_id"] == ward
    [delivery] = item["deliveries"]
    assert delivery["status"] == "PENDING"
    assert ok(client.get(f"{API}/procurement/{po['id']}"))["id"] == po["id"]

    # ... but stock does not change until the goods physically arrive.
    assert balances(client, rid, ward)["total_quantity"] == before

    body = {"note": "arrived"}
    if batched:
        body |= {"batch_number": "LOT-B", "expiry_date": (TODAY + timedelta(days=500)).isoformat()}
    received = ok(client.post(f"{API}/deliveries/{delivery['id']}/receive", json=body), 201)
    assert received["delivery"]["status"] == "RECEIVED"
    assert balances(client, rid, ward)["total_quantity"] == before + quantity
    assert ok(client.get(f"{API}/procurement/{po['id']}"))["status"] == "RECEIVED"
    assert ok(client.get(f"{API}/recommendations/{rec['id']}"))["status"] == "COMPLETED"
    receipt_moves = [m for m in movements(client, rid) if m["movement_type"] == "RECEIPT"]
    assert len(receipt_moves) == 2 and receipt_moves[0]["quantity"] + receipt_moves[1]["quantity"] == 100 + quantity

    # Receiving twice is refused; the ledger still matches the balances.
    again = client.post(f"{API}/deliveries/{delivery['id']}/receive", json=body)
    assert again.status_code == 409, again.text
    assert_ledger_consistent(db)


def test_acceptance_medicine(client, db, ml, locations):
    resource, supplier, rec = run_scenario(client, db, ml, locations, batched=True, resource_body={
        "name": "Amoxicillin 500 mg capsules", "code": "ACC-AMOX", "category": "MEDICINE", "unit": "packages",
        "medicine": {"active_ingredient": "Amoxicillin", "strength": "500 mg", "pharmaceutical_form": "Capsule", "atc_code": "J01CA04"},
    })

    # The user modifies the quantity (original values are kept), then accepts.
    new_qty = rec["suggested_quantity"] + 20
    modified = ok(client.patch(f"{API}/recommendations/{rec['id']}", json={"suggested_quantity": new_qty, "decision_note": "round up"}))
    assert modified["status"] == "MODIFIED"
    assert modified["original_values"]["suggested_quantity"] == rec["suggested_quantity"]

    accept_and_receive(client, db, locations, resource, rec, quantity=new_qty, batched=True)
    # The received stock is a separate batch with its own expiry.
    batches = {b["batch_number"] for b in balances(client, resource["id"], locations["ward"])["balances"]}
    assert batches == {"LOT-A", "LOT-B"}


def test_acceptance_equipment(client, db, ml, locations):
    resource, supplier, rec = run_scenario(client, db, ml, locations, batched=False, resource_body={
        "name": "Volumetric infusion pump", "code": "ACC-PUMP", "category": "MEDICAL_EQUIPMENT", "unit": "pieces",
        "medical_equipment": {"manufacturer": "Example Devices", "model": "VP-1", "equipment_status": "OPERATIONAL"},
    })
    assert rec is None
    ward = locations["ward"]
    # Equipment is ordered by hand: purchase order -> expected delivery -> receipt (no batch).
    po = ok(client.post(f"{API}/procurement", json={"supplier_id": supplier["id"], "items": [
        {"resource_id": resource["id"], "destination_location_id": ward, "quantity": 2}]}), 201)
    [delivery] = po["items"][0]["deliveries"]
    assert balances(client, resource["id"], ward)["total_quantity"] == 40
    ok(client.post(f"{API}/deliveries/{delivery['id']}/receive", json={"note": "arrived"}), 201)
    [bal] = balances(client, resource["id"], ward)["balances"]
    assert bal["batch_id"] is None and bal["quantity"] == 42
    assert_ledger_consistent(db)
