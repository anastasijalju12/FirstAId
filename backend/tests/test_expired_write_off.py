"""One-click write-off of expired stock: ADJUSTMENT movements, never consumption; reserved stock kept; idempotent;
local users only at their own location; the expiry alert resolves."""

from datetime import date, timedelta

from sqlalchemy import func, select

from app.models import Alert, Batch, ConsumptionRecord, InventoryBalance, StockMovement
from app.models.enums import AlertStatus, AlertType, MovementType
from app.services import inventory_service
from tests.helpers import create_medicine, receive

API = "/api/v1/inventory"


def _expire(db, batch_number, days_ago=2):
    batch = db.scalars(select(Batch).where(Batch.batch_number == batch_number)).one()
    batch.expiry_date = date.today() - timedelta(days=days_ago)
    db.commit()
    return batch.id


def _qty(db, batch_id, location_id):
    db.expire_all()
    return db.scalars(select(InventoryBalance).where(InventoryBalance.batch_id == batch_id,
                                                     InventoryBalance.location_id == location_id)).one()


def test_write_off_expired_stock(client, db, world):
    med = create_medicine(client)
    for batch, qty in (("OLD", 30), ("TODAY", 10), ("GOOD", 50)):
        assert receive(client, med["id"], world["ward"], qty, batch=batch).status_code == 201
    old = _expire(db, "OLD")
    today_batch = _expire(db, "TODAY", days_ago=0)  # expires today: still usable today
    client.post("/api/v1/alerts/evaluate")
    consumption_before = db.scalar(select(func.count()).select_from(ConsumptionRecord))

    preview = client.get(f"{API}/expired-write-off").json()
    assert preview["dry_run"] is True and [i["batch_number"] for i in preview["items"]] == ["OLD"]
    assert preview["total_quantity"] == 30 and _qty(db, old, world["ward"]).quantity == 30

    r = client.post(f"{API}/expired-write-off", json={})
    assert r.status_code == 200, r.text
    result = r.json()
    assert result["operation_id"] and result["total_quantity"] == 30
    assert _qty(db, old, world["ward"]).quantity == 0
    assert _qty(db, today_batch, world["ward"]).quantity == 10
    movement = db.scalars(select(StockMovement).where(StockMovement.batch_id == old)
                          .order_by(StockMovement.id.desc())).first()
    assert movement.movement_type == MovementType.ADJUSTMENT and movement.quantity == -30
    assert "Expired write-off" in movement.note
    assert db.scalar(select(func.count()).select_from(ConsumptionRecord)) == consumption_before
    assert inventory_service.ledger_mismatches(db) == []

    again = client.post(f"{API}/expired-write-off", json={}).json()
    assert again["items"] == [] and again["operation_id"] is None

    alerts = db.scalars(select(Alert).where(Alert.alert_type == AlertType.EXPIRING_SOON,
                                            Alert.title.contains("OLD"))).all()
    assert alerts and all(a.status == AlertStatus.RESOLVED for a in alerts)


def test_reserved_stock_is_kept_and_reported(client, db, world):
    med = create_medicine(client)
    assert receive(client, med["id"], world["ward"], 20, batch="R").status_code == 201
    batch_id = _expire(db, "R")
    balance = _qty(db, batch_id, world["ward"])
    balance.reserved_quantity = 5
    db.commit()
    result = client.post(f"{API}/expired-write-off", json={"batch_ids": [batch_id]}).json()
    assert result["total_quantity"] == 15 and result["reserved_kept_total"] == 5
    assert _qty(db, batch_id, world["ward"]).quantity == 5


def test_filters_by_resource_and_location(client, db, world):
    med = create_medicine(client)
    other = create_medicine(client, code="MED-2", name="Ibuprofen 400 mg", atc="M01AE01")
    receive(client, med["id"], world["ward"], 10, batch="A")
    receive(client, med["id"], world["central"], 10, batch="B")
    receive(client, other["id"], world["ward"], 10, batch="C")
    a, b, c = (_expire(db, n) for n in "ABC")
    result = client.post(f"{API}/expired-write-off",
                         json={"location_id": world["ward"], "resource_id": med["id"]}).json()
    assert [i["batch_number"] for i in result["items"]] == ["A"]
    assert _qty(db, b, world["central"]).quantity == 10 and _qty(db, c, world["ward"]).quantity == 10


def test_local_user_only_at_own_location(client, db, world, make_user, login_as):
    med = create_medicine(client)
    receive(client, med["id"], world["ward"], 10, batch="W")
    receive(client, med["id"], world["central"], 10, batch="C")
    w, c = _expire(db, "W"), _expire(db, "C")
    nurse = make_user("nurse@test.example", "LOCAL_USER", world["ward"])
    local = login_as(nurse["email"])
    assert local.post(f"{API}/expired-write-off", json={"location_id": world["central"]}).status_code == 404
    preview = local.get(f"{API}/expired-write-off").json()
    assert [i["batch_number"] for i in preview["items"]] == ["W"]
    result = local.post(f"{API}/expired-write-off", json={}).json()
    assert [i["batch_number"] for i in result["items"]] == ["W"]
    assert _qty(db, c, world["central"]).quantity == 10 and _qty(db, w, world["ward"]).quantity == 0
