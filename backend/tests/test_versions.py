"""Optimistic locking: a client that sends an outdated `version` gets 409 instead of overwriting someone's change."""

from tests.helpers import create_medicine


def test_resource_stale_version(client):
    med = create_medicine(client)
    v = med["version"]
    ok = client.put(f"/api/v1/resources/{med['id']}", json={"version": v, "description": "first edit"})
    assert ok.status_code == 200 and ok.json()["version"] == v + 1
    stale = client.put(f"/api/v1/resources/{med['id']}", json={"version": v, "description": "second edit"})
    assert stale.status_code == 409 and "changed by someone else" in stale.json()["detail"]
    assert client.get(f"/api/v1/resources/{med['id']}").json()["description"] == "first edit"
    # Without a version (older clients, scripts) the change is applied.
    assert client.put(f"/api/v1/resources/{med['id']}", json={"description": "x"}).status_code == 200


def test_alert_stale_version(client, world):
    from app.core.database import get_sessionmaker
    from app.models import Alert
    from app.models.enums import AlertSeverity, AlertStatus, AlertType

    with get_sessionmaker()() as s:
        a = Alert(alert_type=AlertType.LOW_STOCK, severity=AlertSeverity.HIGH, status=AlertStatus.OPEN, title="t",
                  fingerprint="v-test", location_id=world["ward"])
        s.add(a)
        s.commit()
        alert_id = a.id
    read = next(a for a in client.get("/api/v1/alerts").json() if a["id"] == alert_id)
    ok = client.patch(f"/api/v1/alerts/{alert_id}", json={"status": "ACKNOWLEDGED", "version": read["version"]})
    assert ok.status_code == 200 and ok.json()["version"] == read["version"] + 1
    stale = client.patch(f"/api/v1/alerts/{alert_id}", json={"status": "OPEN", "version": read["version"]})
    assert stale.status_code == 409


def test_concurrent_write_caught_by_version_column(db, world):
    """Two sessions load the same row; the second save fails (no lost update), even without a client version."""
    import pytest
    from sqlalchemy.orm.exc import StaleDataError

    from app.core.database import get_sessionmaker
    from app.models import Supplier

    s1, s2 = get_sessionmaker()(), get_sessionmaker()()
    try:
        a, b = s1.get(Supplier, world["supplier"]), s2.get(Supplier, world["supplier"])
        a.address = "Street 1"
        s1.commit()
        b.address = "Street 2"
        with pytest.raises(StaleDataError):
            s2.commit()
    finally:
        s1.close()
        s2.close()
