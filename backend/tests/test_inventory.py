import threading
import time
from datetime import timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError

from app.core.database import get_sessionmaker
from app.core.errors import InsufficientStockError
from app.schemas.inventory import ConsumptionCreate
from app.services import inventory_service
from tests.helpers import TODAY, create_equipment, create_medicine, receive, stock


def movements(client, **params):
    return client.get("/api/v1/inventory/movements", params=params).json()


# ------------------------------------------------------------------ receipts


def test_receipt_creates_batch_balance_and_movement(client, world):
    med = create_medicine(client)
    r = receive(client, med["id"], world["central"], 100, batch="B1", supplier_id=world["supplier"],
                unit_cost="12.50")
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["movements"][0]["movement_type"] == "RECEIPT"
    assert body["movements"][0]["quantity"] == 100
    bal = body["balances"][0]
    assert bal["batch_number"] == "B1" and bal["quantity"] == 100 and bal["available_quantity"] == 100
    assert bal["unit_cost"] == 12.5
    # second receipt into the same batch adds to the same balance row
    receive(client, med["id"], world["central"], 20, batch="B1")
    assert stock(client, med["id"]) == 120
    assert len(client.get("/api/v1/inventory", params={"resource_id": med["id"]}).json()) == 1


def test_medicine_requires_batch_and_equipment_rejects_it(client, world):
    med = create_medicine(client)
    eq = create_equipment(client)
    assert receive(client, med["id"], world["central"], 10).status_code == 422
    assert receive(client, eq["id"], world["central"], 2, batch="X").status_code == 422
    assert receive(client, eq["id"], world["central"], 2).status_code == 201
    assert receive(client, eq["id"], world["central"], 3).status_code == 201
    # NULL batch: still exactly one balance row (NULLS NOT DISTINCT unique constraint)
    rows = client.get("/api/v1/inventory", params={"resource_id": eq["id"]}).json()
    assert len(rows) == 1 and rows[0]["quantity"] == 5 and rows[0]["batch_id"] is None


def test_receipt_rejections(client, world):
    med = create_medicine(client)
    assert receive(client, med["id"], world["central"], 0, batch="B1").status_code == 422
    assert receive(client, med["id"], 999, 5, batch="B1").status_code == 404
    assert receive(client, 999, world["central"], 5, batch="B1").status_code == 404
    receive(client, med["id"], world["central"], 5, batch="B1", expiry_days=100)
    # same batch number with a different expiry date
    assert receive(client, med["id"], world["central"], 5, batch="B1", expiry_days=200).status_code == 409
    # duplicate delivery-note number
    assert receive(client, med["id"], world["central"], 5, batch="B2", document_number="DN-1").status_code == 201
    r = receive(client, med["id"], world["central"], 5, batch="B2", document_number="DN-1")
    assert r.status_code == 409
    assert stock(client, med["id"]) == 10
    # inactive resource cannot be received
    client.delete(f"/api/v1/resources/{med['id']}")
    assert receive(client, med["id"], world["central"], 5, batch="B1", expiry_days=100).status_code == 409


# --------------------------------------------------------------- consumption


def test_consumption_is_fefo_and_split_across_batches(client, world):
    med = create_medicine(client)
    receive(client, med["id"], world["ward"], 10, batch="LATE", expiry_days=300)
    receive(client, med["id"], world["ward"], 5, batch="EARLY", expiry_days=30)
    r = client.post("/api/v1/inventory/consumption",
                    json={"resource_id": med["id"], "location_id": world["ward"], "quantity": 8})
    assert r.status_code == 201, r.text
    taken = {m["batch_number"]: m["quantity"] for m in r.json()["movements"]}
    assert taken == {"EARLY": -5, "LATE": -3}
    assert stock(client, med["id"]) == 7
    hist = client.get(f"/api/v1/forecasts/{med['id']}", params={"location_id": world["ward"]}).json()["history"]
    assert hist[-1]["quantity"] == 8  # consumption history for ML


def test_consumption_skips_expired_batches(client, world):
    med = create_medicine(client)
    receive(client, med["id"], world["ward"], 10, batch="OLD", expiry_days=-1)
    receive(client, med["id"], world["ward"], 4, batch="OK", expiry_days=100)
    r = client.post("/api/v1/inventory/consumption",
                    json={"resource_id": med["id"], "location_id": world["ward"], "quantity": 5})
    assert r.status_code == 409
    assert r.json()["available"] == 4
    batch_id = client.get("/api/v1/inventory", params={"search": "OLD"}).json()[0]["batch_id"]
    r = client.post("/api/v1/inventory/consumption",
                    json={"resource_id": med["id"], "location_id": world["ward"], "quantity": 1,
                          "batch_id": batch_id})
    assert r.status_code == 409


def test_insufficient_stock_changes_nothing(client, world):
    med = create_medicine(client)
    receive(client, med["id"], world["ward"], 3, batch="A", expiry_days=30)
    receive(client, med["id"], world["ward"], 3, batch="B", expiry_days=60)
    before = len(movements(client))
    r = client.post("/api/v1/inventory/consumption",
                    json={"resource_id": med["id"], "location_id": world["ward"], "quantity": 7})
    assert r.status_code == 409 and r.json()["available"] == 6
    assert stock(client, med["id"]) == 6
    assert len(movements(client)) == before


def test_consumption_date_cannot_be_future(client, world):
    eq = create_equipment(client)
    receive(client, eq["id"], world["ward"], 3)
    r = client.post("/api/v1/inventory/consumption",
                    json={"resource_id": eq["id"], "location_id": world["ward"], "quantity": 1,
                          "consumption_date": (TODAY + timedelta(days=1)).isoformat()})
    assert r.status_code == 422


# ----------------------------------------------------------------- transfers


def test_transfer_moves_stock_without_consumption(client, world):
    med = create_medicine(client)
    receive(client, med["id"], world["central"], 50, batch="B1")
    r = client.post("/api/v1/inventory/transfers",
                    json={"resource_id": med["id"], "from_location_id": world["central"],
                          "to_location_id": world["ward"], "quantity": 20})
    assert r.status_code == 201, r.text
    types = sorted((m["movement_type"], m["quantity"]) for m in r.json()["movements"])
    assert types == [("TRANSFER_IN", 20), ("TRANSFER_OUT", -20)]
    assert len({m["operation_id"] for m in r.json()["movements"]}) == 1
    assert stock(client, med["id"], world["central"]) == 30
    assert stock(client, med["id"], world["ward"]) == 20
    assert stock(client, med["id"]) == 50
    # same batch at destination
    ward_rows = client.get("/api/v1/inventory", params={"location_id": world["ward"]}).json()
    assert ward_rows[0]["batch_number"] == "B1"
    # transfers never appear in the consumption history
    hist = client.get(f"/api/v1/forecasts/{med['id']}").json()["history"]
    assert sum(p["quantity"] for p in hist) == 0


def test_transfer_validation(client, world):
    med = create_medicine(client)
    receive(client, med["id"], world["central"], 5, batch="B1")
    same = client.post("/api/v1/inventory/transfers",
                       json={"resource_id": med["id"], "from_location_id": world["central"],
                             "to_location_id": world["central"], "quantity": 1})
    assert same.status_code == 422
    too_much = client.post("/api/v1/inventory/transfers",
                           json={"resource_id": med["id"], "from_location_id": world["central"],
                                 "to_location_id": world["ward"], "quantity": 6})
    assert too_much.status_code == 409
    assert stock(client, med["id"], world["ward"]) == 0


# --------------------------------------------------------------- adjustments


def test_adjustments(client, world):
    med = create_medicine(client)
    eq = create_equipment(client)
    receive(client, med["id"], world["central"], 10, batch="B1")
    batch_id = client.get("/api/v1/inventory").json()[0]["batch_id"]
    base = {"resource_id": med["id"], "location_id": world["central"]}
    assert client.post("/api/v1/inventory/adjustments",
                       json={**base, "quantity_change": -2, "note": "count"}).status_code == 422  # no batch
    assert client.post("/api/v1/inventory/adjustments",
                       json={**base, "batch_id": batch_id, "quantity_change": -2}).status_code == 422  # no reason
    r = client.post("/api/v1/inventory/adjustments",
                    json={**base, "batch_id": batch_id, "quantity_change": -2, "note": "Broken packages"})
    assert r.status_code == 201 and r.json()["movements"][0]["movement_type"] == "ADJUSTMENT"
    assert stock(client, med["id"]) == 8
    r = client.post("/api/v1/inventory/adjustments",
                    json={**base, "batch_id": batch_id, "quantity_change": -9, "note": "count"})
    assert r.status_code == 409
    r = client.post("/api/v1/inventory/adjustments",
                    json={"resource_id": eq["id"], "location_id": world["ward"], "quantity_change": 3,
                          "note": "Found during stock count"})
    assert r.status_code == 201
    assert stock(client, eq["id"]) == 3


# ------------------------------------------------------- queries and history


def test_expiring_and_movement_filters(client, world):
    med = create_medicine(client)
    receive(client, med["id"], world["central"], 10, batch="SOON", expiry_days=10)
    receive(client, med["id"], world["central"], 10, batch="LATER", expiry_days=200)
    receive(client, med["id"], world["central"], 10, batch="GONE", expiry_days=-2)
    exp = client.get("/api/v1/inventory/expiring", params={"days": 30}).json()
    assert [(e["batch_number"], e["days_to_expiry"], e["is_expired"]) for e in exp] == [
        ("GONE", -2, True), ("SOON", 10, False)]
    client.post("/api/v1/inventory/consumption",
                json={"resource_id": med["id"], "location_id": world["central"], "quantity": 1})
    assert len(movements(client, movement_type="CONSUMPTION")) == 1
    assert len(movements(client, movement_type="RECEIPT")) == 3
    assert len(movements(client, location_id=world["ward"])) == 0
    assert client.get("/api/v1/inventory", params={"expiring_before": (TODAY + timedelta(days=30)).isoformat()}
                      ).headers["X-Total-Count"] == "2"


def test_ledger_always_matches_balances(client, world, db):
    med = create_medicine(client)
    eq = create_equipment(client)
    receive(client, med["id"], world["central"], 40, batch="B1", expiry_days=50)
    receive(client, med["id"], world["central"], 40, batch="B2", expiry_days=90)
    receive(client, eq["id"], world["central"], 6)
    client.post("/api/v1/inventory/transfers", json={"resource_id": med["id"], "from_location_id": world["central"],
                                                     "to_location_id": world["ward"], "quantity": 50})
    client.post("/api/v1/inventory/consumption", json={"resource_id": med["id"], "location_id": world["ward"],
                                                       "quantity": 45})
    client.post("/api/v1/inventory/transfers", json={"resource_id": eq["id"], "from_location_id": world["central"],
                                                     "to_location_id": world["ward_b"], "quantity": 2})
    client.post("/api/v1/inventory/consumption", json={"resource_id": med["id"], "location_id": world["ward"],
                                                       "quantity": 99})  # fails, must leave no trace
    assert inventory_service.ledger_mismatches(db) == []
    assert stock(client, med["id"]) == 35 and stock(client, eq["id"]) == 6


# ------------------------------------------------------------- DB guarantees


def test_database_blocks_negative_stock_and_history_edits(client, world, db):
    med = create_medicine(client)
    receive(client, med["id"], world["central"], 5, batch="B1")
    with pytest.raises(IntegrityError):
        db.execute(text("UPDATE inventory_balances SET quantity = -1"))
    db.rollback()
    with pytest.raises(DBAPIError, match="append-only"):
        db.execute(text("UPDATE stock_movements SET quantity = 50"))
    db.rollback()
    with pytest.raises(DBAPIError, match="append-only"):
        db.execute(text("DELETE FROM stock_movements"))
    db.rollback()
    with pytest.raises(IntegrityError):  # second NULL-batch row for the same location/resource
        db.execute(text(
            "INSERT INTO inventory_balances (location_id, resource_id, batch_id, quantity, reserved_quantity, "
            "updated_at) VALUES (:l, :r, NULL, 0, 0, now()), (:l, :r, NULL, 0, 0, now())"
        ), {"l": world["ward"], "r": med["id"]})
    db.rollback()


def test_concurrent_consumption_never_oversells(client, world):
    """Session A takes 7 of 10 and keeps its transaction open; session B then asks for 7 too.
    With row locks B waits for A, re-reads the balance (3) and is refused. Without locks B would
    read the stale 10 and overwrite A's update (lost update)."""
    eq = create_equipment(client)
    receive(client, eq["id"], world["ward"], 10)
    session_a = get_sessionmaker()()
    inventory_service.consume(
        session_a, ConsumptionCreate(resource_id=eq["id"], location_id=world["ward"], quantity=7), commit=False
    )
    result: list[str] = []

    def worker_b():
        session_b = get_sessionmaker()()
        try:
            inventory_service.consume(
                session_b, ConsumptionCreate(resource_id=eq["id"], location_id=world["ward"], quantity=7)
            )
            result.append("ok")
        except InsufficientStockError:
            result.append("insufficient")
        finally:
            session_b.close()

    t = threading.Thread(target=worker_b)
    t.start()
    time.sleep(0.5)  # B is now blocked on A's row lock
    assert result == []
    session_a.commit()
    session_a.close()
    t.join(timeout=10)
    assert result == ["insufficient"]
    assert stock(client, eq["id"]) == 3


# ------------------------------------------------------------------ totals per resource


def test_stock_summary_totals_per_resource(client, world, db):
    med = create_medicine(client)
    eq = create_equipment(client)
    idle = create_medicine(client, code="MED-2", name="Ibuprofen 400 mg")  # active, no stock
    gone = create_medicine(client, code="MED-3", name="Old drug")
    client.delete(f"/api/v1/resources/{gone['id']}")  # inactive: hidden by default
    assert receive(client, med["id"], world["central"], 100, batch="B1", expiry_days=10).status_code == 201
    assert receive(client, med["id"], world["central"], 50, batch="B2", expiry_days=200).status_code == 201
    assert receive(client, med["id"], world["ward"], 30, batch="B1", expiry_days=10).status_code == 201
    assert receive(client, eq["id"], world["ward"], 4).status_code == 201

    rows = {r["resource_id"]: r for r in client.get("/api/v1/inventory/summary").json()}
    assert set(rows) == {med["id"], eq["id"], idle["id"]}
    m = rows[med["id"]]
    assert (m["total_quantity"], m["total_available"], m["usable_available"]) == (180, 180, 180)
    assert (m["location_count"], m["batch_count"], m["expired_quantity"]) == (2, 2, 0)
    assert m["nearest_expiry"] == (TODAY + timedelta(days=10)).isoformat()
    assert {(l["location_id"], l["quantity"], l["batch_count"]) for l in m["locations"]} == {
        (world["central"], 150, 2), (world["ward"], 30, 1)
    }
    assert sum(l["quantity"] for l in m["locations"]) == m["total_quantity"] == stock(client, med["id"])
    e = rows[eq["id"]]
    assert (e["total_quantity"], e["batch_count"], e["nearest_expiry"]) == (4, 0, None)
    assert rows[idle["id"]]["total_quantity"] == 0 and rows[idle["id"]]["locations"] == []

    # Filters: location and category; inactive resources on request.
    ward = client.get("/api/v1/inventory/summary", params={"location_id": world["ward"], "category": "MEDICINE"}).json()
    assert [(r["resource_id"], r["total_quantity"]) for r in ward] == [(idle["id"], 0), (med["id"], 30)]
    with_inactive = client.get("/api/v1/inventory/summary", params={"include_inactive": True}).json()
    assert gone["id"] in {r["resource_id"] for r in with_inactive}

    # When B1 has expired, it no longer counts as usable and the nearest expiry moves to B2.
    later = inventory_service.stock_summary(db, resource_id=med["id"], today=TODAY + timedelta(days=11))[0]
    assert (later.expired_quantity, later.usable_available) == (130, 50)
    assert later.nearest_expiry == TODAY + timedelta(days=200)


def test_use_first_marks_the_batch_fefo_takes_next(client, world):
    med = create_medicine(client)
    eq = create_equipment(client)
    receive(client, med["id"], world["central"], 10, batch="LATE", expiry_days=300)
    receive(client, med["id"], world["central"], 10, batch="SOON", expiry_days=20)
    receive(client, med["id"], world["ward"], 5, batch="ONLY", expiry_days=50)
    receive(client, eq["id"], world["central"], 3)

    rows = client.get("/api/v1/inventory", params={"limit": 500}).json()
    flags = {(r["location_id"], r["batch_number"] or "eq"): r["use_first"] for r in rows}
    # Two usable batches at central: the earlier expiry is marked; a single batch needs no hint.
    assert flags == {(world["central"], "LATE"): False, (world["central"], "SOON"): True,
                     (world["ward"], "ONLY"): False, (world["central"], "eq"): False}

    # The flag matches what automatic consumption actually takes.
    r = client.post("/api/v1/inventory/consumption", json={"resource_id": med["id"], "location_id": world["central"], "quantity": 1})
    assert r.json()["movements"][0]["batch_number"] == "SOON"

    # Once SOON is used up, LATE is the only batch left, so nothing is marked.
    client.post("/api/v1/inventory/consumption", json={"resource_id": med["id"], "location_id": world["central"], "quantity": 9})
    rows = client.get("/api/v1/inventory", params={"resource_id": med["id"], "location_id": world["central"]}).json()
    assert [(r["batch_number"], r["use_first"]) for r in rows] == [("LATE", False)]
