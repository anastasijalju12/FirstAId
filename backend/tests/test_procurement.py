import threading
import time
from datetime import timedelta

from sqlalchemy import text

from app.core.database import get_sessionmaker
from app.core.errors import ConflictError
from app.schemas.procurement import DeliveryReceive
from app.services import procurement_service
from tests.helpers import TODAY, create_equipment, create_medicine, stock


def make_supplier(client, name="Pharma One", tax_id="111"):
    r = client.post("/api/v1/suppliers", json={"name": name, "tax_id": tax_id, "email": "a@example.com"})
    assert r.status_code == 201, r.text
    return r.json()


def make_offer(client, supplier_id, resource_id, price="10.00", lead=5, moq=1, available=None):
    r = client.post("/api/v1/supplier-offers", json={
        "supplier_id": supplier_id, "resource_id": resource_id, "unit_price": price, "lead_time_days": lead,
        "minimum_order_quantity": moq, "available_quantity": available})
    assert r.status_code == 201, r.text
    return r.json()


def make_delivery(client, supplier_id, resource_id, location_id, qty=10, days=3):
    r = client.post("/api/v1/deliveries", json={
        "supplier_id": supplier_id, "resource_id": resource_id, "destination_location_id": location_id,
        "quantity": qty, "expected_date": (TODAY + timedelta(days=days)).isoformat()})
    assert r.status_code == 201, r.text
    return r.json()


def test_suppliers(client, world):
    s = make_supplier(client)
    assert client.get(f"/api/v1/suppliers/{s['id']}").json()["name"] == "Pharma One"
    assert client.post("/api/v1/suppliers", json={"name": "Dup", "tax_id": "111"}).status_code == 409
    assert client.post("/api/v1/suppliers", json={"name": "Bad", "email": "not-an-email"}).status_code == 422
    assert client.get("/api/v1/suppliers/999").status_code == 404
    assert len(client.get("/api/v1/suppliers", params={"search": "pharma"}).json()) == 1


def test_offers_latest_is_current(client, world):
    s = make_supplier(client)
    med = create_medicine(client)
    make_offer(client, s["id"], med["id"], price="10.00")
    make_offer(client, s["id"], med["id"], price="9.50")
    current = client.get("/api/v1/supplier-offers", params={"resource_id": med["id"]}).json()
    assert [o["unit_price"] for o in current] == [9.5]
    all_offers = client.get("/api/v1/supplier-offers", params={"resource_id": med["id"], "current_only": False})
    assert [o["is_current"] for o in all_offers.json()] == [True, False]
    bad = client.post("/api/v1/supplier-offers", json={"supplier_id": s["id"], "resource_id": med["id"],
                                                       "unit_price": "-1", "lead_time_days": 2})
    assert bad.status_code == 422


def test_expected_delivery_is_not_stock_and_receipt_is_once(client, world):
    s = make_supplier(client)
    med = create_medicine(client)
    d = make_delivery(client, s["id"], med["id"], world["central"], qty=40)
    assert d["status"] == "PENDING"
    assert stock(client, med["id"]) == 0  # expected, not physical

    # medicines need batch + expiry on receipt
    assert client.post(f"/api/v1/deliveries/{d['id']}/receive", json={}).status_code == 422
    body = {"batch_number": "LOT-1", "expiry_date": (TODAY + timedelta(days=400)).isoformat(), "unit_cost": "7.25"}
    r = client.post(f"/api/v1/deliveries/{d['id']}/receive", json=body)
    assert r.status_code == 201, r.text
    out = r.json()
    assert out["delivery"]["status"] == "RECEIVED" and out["delivery"]["received_quantity"] == 40
    mv = out["stock"]["movements"][0]
    assert (mv["movement_type"], mv["quantity"], mv["reference_type"], mv["reference_id"]) == (
        "RECEIPT", 40, "DELIVERY", d["id"])
    assert out["stock"]["balances"][0]["unit_cost"] == 7.25
    assert stock(client, med["id"]) == 40

    again = client.post(f"/api/v1/deliveries/{d['id']}/receive", json={**body, "batch_number": "LOT-2"})
    assert again.status_code == 409
    assert stock(client, med["id"]) == 40
    assert client.patch(f"/api/v1/deliveries/{d['id']}", json={"status": "CANCELLED"}).status_code == 409


def test_delivery_status_transitions_and_partial_quantity(client, world):
    s = make_supplier(client)
    eq = create_equipment(client)
    d = make_delivery(client, s["id"], eq["id"], world["ward"], qty=5)
    assert client.patch(f"/api/v1/deliveries/{d['id']}", json={"status": "RECEIVED"}).status_code == 422
    r = client.patch(f"/api/v1/deliveries/{d['id']}", json={"status": "DELAYED", "note": "late"})
    assert r.json()["status"] == "DELAYED"
    assert client.patch(f"/api/v1/deliveries/{d['id']}", json={"status": "IN_TRANSIT"}).json()["status"] == "IN_TRANSIT"
    r = client.post(f"/api/v1/deliveries/{d['id']}/receive", json={"received_quantity": 4})
    assert r.status_code == 201 and r.json()["delivery"]["received_quantity"] == 4
    assert stock(client, eq["id"]) == 4

    d2 = make_delivery(client, s["id"], eq["id"], world["ward"])
    client.patch(f"/api/v1/deliveries/{d2['id']}", json={"status": "CANCELLED"})
    assert client.post(f"/api/v1/deliveries/{d2['id']}/receive", json={}).status_code == 409
    assert stock(client, eq["id"]) == 4
    assert len(client.get("/api/v1/deliveries", params={"status": "CANCELLED"}).json()) == 1


def test_purchase_order_creates_deliveries_and_tracks_status(client, world):
    s = make_supplier(client)
    med = create_medicine(client)
    eq = create_equipment(client)
    make_offer(client, s["id"], med["id"], price="12.00", lead=4)
    r = client.post("/api/v1/procurement", json={"supplier_id": s["id"], "note": "monthly", "items": [
        {"resource_id": med["id"], "destination_location_id": world["central"], "quantity": 100},
        {"resource_id": eq["id"], "destination_location_id": world["ward"], "quantity": 2, "unit_price": "500.00"},
    ]})
    assert r.status_code == 201, r.text
    po = r.json()
    assert po["status"] == "ORDERED" and po["total_cost"] == 100 * 12 + 2 * 500
    med_item = po["items"][0]
    assert med_item["unit_price"] == 12.0  # from the current offer
    assert med_item["deliveries"][0]["expected_date"] == (TODAY + timedelta(days=4)).isoformat()
    assert stock(client, med["id"]) == 0 and stock(client, eq["id"]) == 0

    eq_delivery = po["items"][1]["deliveries"][0]["id"]
    client.post(f"/api/v1/deliveries/{eq_delivery}/receive", json={})
    assert client.get(f"/api/v1/procurement/{po['id']}").json()["status"] == "PARTIALLY_RECEIVED"
    med_delivery = med_item["deliveries"][0]["id"]
    r = client.post(f"/api/v1/deliveries/{med_delivery}/receive",
                    json={"batch_number": "P1", "expiry_date": (TODAY + timedelta(days=500)).isoformat()})
    assert r.json()["stock"]["balances"][0]["unit_cost"] == 12.0  # PO price used as batch cost
    assert client.get(f"/api/v1/procurement/{po['id']}").json()["status"] == "RECEIVED"
    assert stock(client, med["id"]) == 100 and stock(client, eq["id"]) == 2
    assert client.get("/api/v1/procurement", params={"status": "RECEIVED"}).headers["X-Total-Count"] == "1"


def test_purchase_order_validation(client, world):
    s = make_supplier(client)
    med = create_medicine(client)
    assert client.post("/api/v1/procurement", json={"supplier_id": s["id"], "items": []}).status_code == 422
    assert client.post("/api/v1/procurement", json={"supplier_id": 999, "items": [
        {"resource_id": med["id"], "destination_location_id": world["central"], "quantity": 1}]}).status_code == 404
    r = client.post("/api/v1/procurement", json={"supplier_id": s["id"], "items": [
        {"resource_id": med["id"], "destination_location_id": 999, "quantity": 1}]})
    assert r.status_code == 404
    assert client.get("/api/v1/procurement").json() == []  # nothing half-created
    assert client.get("/api/v1/procurement/999").status_code == 404


def test_concurrent_double_receipt_is_blocked(client, world):
    """Session A locks the delivery and marks it received (transaction still open). Session B's receipt
    waits on the row lock, then sees RECEIVED and is refused."""
    s = make_supplier(client)
    eq = create_equipment(client)
    d = make_delivery(client, s["id"], eq["id"], world["ward"], qty=3)
    session_a = get_sessionmaker()()
    session_a.execute(text("SELECT id FROM expected_deliveries WHERE id = :i FOR UPDATE"), {"i": d["id"]})
    session_a.execute(text("UPDATE expected_deliveries SET status = 'RECEIVED' WHERE id = :i"), {"i": d["id"]})
    result: list[str] = []

    def worker_b():
        session_b = get_sessionmaker()()
        try:
            procurement_service.receive_delivery(session_b, d["id"], DeliveryReceive())
            result.append("received")
        except ConflictError:
            result.append("conflict")
        finally:
            session_b.close()

    t = threading.Thread(target=worker_b)
    t.start()
    time.sleep(0.5)
    assert result == []
    session_a.commit()
    session_a.close()
    t.join(timeout=10)
    assert result == ["conflict"]
    assert stock(client, eq["id"]) == 0
