"""The demo seed without an ML service (tests select the mock): a consistent ledger, one example of each rule alert,
the order request story, and nothing simulated."""

import secrets
from collections import Counter

from sqlalchemy import func, select

from app.models import Alert, ExpectedDelivery, Forecast, PurchaseRequest, Recommendation, StockMovement, User
from app.models.enums import AlertStatus, MovementType
from app.services import inventory_service


def test_demo_seed(db, monkeypatch):
    from app import seed

    for name in ("SEED_DEMO_ADMIN_PASSWORD", "SEED_DEMO_LOCAL_PASSWORD"):
        monkeypatch.setenv(name, secrets.token_urlsafe(12))
    seed.run(reset_first=True)

    assert inventory_service.ledger_mismatches(db) == []
    assert db.scalar(select(func.count()).select_from(Forecast)) == 0  # no ML here, and nothing simulated
    assert db.scalar(select(func.count()).select_from(Recommendation)) == 0
    open_alerts = db.scalars(select(Alert).where(Alert.status != AlertStatus.RESOLVED)).all()
    titles = " | ".join(a.title for a in open_alerts)
    assert len(open_alerts) == 3, titles
    assert "PARA-SHORTDATE-01 expired" in titles and "IBU-SHORTDATE-01 expires in 12 days" in titles
    assert "is delayed" in titles
    assert sorted(r.status.value for r in db.scalars(select(PurchaseRequest))) == ["APPROVED", "REJECTED", "SUBMITTED"]
    assert Counter(d.status.value for d in db.scalars(select(ExpectedDelivery)))["DELAYED"] == 1
    write_off = db.scalars(select(StockMovement).where(StockMovement.note.contains("Expired write-off"))).all()
    assert write_off and all(m.movement_type == MovementType.ADJUSTMENT for m in write_off)
    users = {u.id for u in db.scalars(select(User).where(User.location_id.is_not(None)))}
    consumers = set(db.scalars(select(StockMovement.created_by_user_id).where(
        StockMovement.movement_type == MovementType.CONSUMPTION).distinct()))
    assert consumers == users  # consumption is recorded by each ward's user
