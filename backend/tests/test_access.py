"""LOCAL_USER scope: admin-only endpoints are refused, other locations are invisible (404, as if they did not exist)."""

import re
from datetime import timedelta

import pytest

from tests.helpers import TODAY, create_medicine, receive

ADMIN_ONLY_PREFIXES = ("/api/v1/suppliers", "/api/v1/supplier-offers", "/api/v1/procurement", "/api/v1/forecasts",
                       "/api/v1/recommendations", "/api/v1/users")
ADMIN_ONLY_ROUTES = {
    ("POST", "/api/v1/resources"), ("PUT", "/api/v1/resources/1"), ("DELETE", "/api/v1/resources/1"),
    ("POST", "/api/v1/resources/1/activate"), ("POST", "/api/v1/locations"),
    ("POST", "/api/v1/inventory/receipts"), ("POST", "/api/v1/inventory/transfers"),
    ("POST", "/api/v1/deliveries"), ("PATCH", "/api/v1/deliveries/1"), ("POST", "/api/v1/alerts/evaluate"),
    ("GET", "/api/v1/dashboard/summary"),
}


def admin_only_routes():
    from app.main import app

    for path, ops in app.openapi()["paths"].items():
        concrete = re.sub(r"\{[^}]+\}", "1", path)
        for method in ops:
            m = method.upper()
            if concrete.startswith(ADMIN_ONLY_PREFIXES) or (m, concrete) in ADMIN_ONLY_ROUTES:
                yield m, concrete


@pytest.fixture
def scene(client, world, make_user, login_as):
    """Stock at the ward (the local user's location) and at the central store; a delivery to each; alerts."""
    med = create_medicine(client)
    receive(client, med["id"], world["ward"], 20, batch="W1", unit_cost="3.50")
    receive(client, med["id"], world["central"], 500, batch="C1", unit_cost="3.50")
    deliveries = {}
    for loc in ("ward", "central"):
        r = client.post("/api/v1/deliveries", json={
            "supplier_id": world["supplier"], "resource_id": med["id"], "destination_location_id": world[loc],
            "quantity": 10, "expected_date": (TODAY + timedelta(days=2)).isoformat()})
        assert r.status_code == 201, r.text
        deliveries[loc] = r.json()["id"]
    from app.models import Alert
    from app.models.enums import AlertSeverity, AlertStatus, AlertType
    from app.core.database import get_sessionmaker

    alerts = {}
    with get_sessionmaker()() as s:
        for loc in ("ward", "central"):
            a = Alert(alert_type=AlertType.LOW_STOCK, severity=AlertSeverity.HIGH, status=AlertStatus.OPEN,
                      title=f"Low at {loc}", fingerprint=f"test-{loc}", resource_id=med["id"], location_id=world[loc])
            s.add(a)
            s.commit()
            alerts[loc] = a.id
    nurse = make_user("nurse@test.example", "LOCAL_USER", world["ward"], full_name="Ward Nurse")
    return {"med": med, "deliveries": deliveries, "alerts": alerts, "nurse": login_as(nurse["email"])}


def test_local_user_is_refused_admin_endpoints(scene):
    nurse = scene["nurse"]
    checked = 0
    for method, path in admin_only_routes():
        r = nurse.request(method, path, json={})
        assert r.status_code == 403, (method, path, r.status_code, r.text[:120])
        checked += 1
    assert checked >= 30


def test_local_user_sees_only_own_location(scene, world):
    nurse, med = scene["nurse"], scene["med"]
    other = world["central"]
    assert [loc["id"] for loc in nurse.get("/api/v1/locations").json()] == [world["ward"]]
    assert nurse.get(f"/api/v1/locations/{other}").status_code == 404
    assert nurse.get("/api/v1/locations/999").status_code == 404  # same answer as for a missing one

    inv = nurse.get("/api/v1/inventory").json()
    assert {b["location_id"] for b in inv} == {world["ward"]}
    assert all(b["unit_cost"] is None for b in inv)  # no prices
    assert nurse.get("/api/v1/inventory", params={"location_id": other}).status_code == 404
    summary = nurse.get("/api/v1/inventory/summary").json()
    row = next(r for r in summary if r["resource_id"] == med["id"])
    assert row["total_quantity"] == 20 and [loc["location_id"] for loc in row["locations"]] == [world["ward"]]
    stock = nurse.get(f"/api/v1/inventory/{med['id']}").json()
    assert stock["total_quantity"] == 20 and {b["location_id"] for b in stock["balances"]} == {world["ward"]}
    assert nurse.get(f"/api/v1/inventory/{med['id']}", params={"location_id": other}).status_code == 404
    moves = nurse.get("/api/v1/inventory/movements").json()
    assert moves and {m["location_id"] for m in moves} == {world["ward"]}
    assert nurse.get("/api/v1/inventory/expiring", params={"days": 3650}).json()[0]["unit_cost"] is None

    dels = nurse.get("/api/v1/deliveries").json()
    assert [d["id"] for d in dels] == [scene["deliveries"]["ward"]]
    assert nurse.get(f"/api/v1/deliveries/{scene['deliveries']['central']}").status_code == 404
    alerts = nurse.get("/api/v1/alerts").json()
    assert [a["id"] for a in alerts] == [scene["alerts"]["ward"]]
    assert all(a["suggested_actions"] == [] for a in alerts)

    dash = nurse.get("/api/v1/dashboard/location").json()
    assert dash["location_id"] == world["ward"] and dash["total_stock_quantity"] == 20
    assert [a["id"] for a in dash["alerts"]] == [scene["alerts"]["ward"]]
    assert nurse.get("/api/v1/dashboard/location", params={"location_id": other}).status_code == 404
    counts = nurse.get("/api/v1/dashboard/attention").json()
    assert counts["open_alerts"] == 1 and counts["pending_recommendations"] == 0
    assert nurse.get("/api/v1/resources").status_code == 200  # read-only catalog


def test_local_user_actions_at_own_location_only(scene, world):
    nurse, med = scene["nurse"], scene["med"]
    # Alerts first (stock changes below re-run the rules, which resolve these artificial alerts).
    # Acknowledge / unacknowledge their own; not resolve; not other locations'.
    own, foreign = scene["alerts"]["ward"], scene["alerts"]["central"]
    ack = nurse.patch(f"/api/v1/alerts/{own}", json={"status": "ACKNOWLEDGED"})
    assert ack.status_code == 200, ack.text
    assert ack.json()["status_changed_by_name"] == "Ward Nurse"
    assert nurse.patch(f"/api/v1/alerts/{own}", json={"status": "OPEN"}).status_code == 200
    assert nurse.patch(f"/api/v1/alerts/{own}", json={"status": "RESOLVED"}).status_code == 403
    assert nurse.patch(f"/api/v1/alerts/{foreign}", json={"status": "ACKNOWLEDGED"}).status_code == 404

    ok = nurse.post("/api/v1/inventory/consumption", json={"resource_id": med["id"], "location_id": world["ward"],
                                                           "quantity": 2})
    assert ok.status_code == 201
    assert ok.json()["movements"][0]["created_by_name"] == "Ward Nurse"
    assert nurse.post("/api/v1/inventory/consumption", json={"resource_id": med["id"], "location_id": world["central"],
                                                             "quantity": 1}).status_code == 404
    batch = nurse.get("/api/v1/inventory").json()[0]["batch_id"]
    assert nurse.post("/api/v1/inventory/adjustments", json={
        "resource_id": med["id"], "location_id": world["ward"], "batch_id": batch, "quantity_change": -1,
        "note": "count"}).status_code == 201
    assert nurse.post("/api/v1/inventory/adjustments", json={
        "resource_id": med["id"], "location_id": world["central"], "batch_id": batch, "quantity_change": -1,
        "note": "count"}).status_code == 404

    # Deliveries: only to their own location, and their unit cost is ignored.
    other = nurse.post(f"/api/v1/deliveries/{scene['deliveries']['central']}/receive",
                       json={"batch_number": "X", "expiry_date": (TODAY + timedelta(days=300)).isoformat()})
    assert other.status_code == 404
    r = nurse.post(f"/api/v1/deliveries/{scene['deliveries']['ward']}/receive",
                   json={"batch_number": "W2", "expiry_date": (TODAY + timedelta(days=300)).isoformat(), "unit_cost": "99"})
    assert r.status_code == 201, r.text
    assert r.json()["delivery"]["received_by_name"] == "Ward Nurse"
