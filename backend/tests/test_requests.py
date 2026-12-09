"""Order requests (local user -> admin board) and notifications."""

import threading

import pytest

from tests.helpers import create_medicine


@pytest.fixture
def setup(client, world, make_user, login_as):
    med = create_medicine(client)
    r = client.post("/api/v1/supplier-offers", json={
        "supplier_id": world["supplier"], "resource_id": med["id"], "unit_price": "2.40", "lead_time_days": 5,
        "minimum_order_quantity": 1, "available_quantity": 1000})
    assert r.status_code == 201, r.text
    make_user("second.admin@test.example", "ADMIN", full_name="Second Admin")
    make_user("nurse@test.example", "LOCAL_USER", world["ward"], full_name="Ward Nurse")
    make_user("other.nurse@test.example", "LOCAL_USER", world["ward_b"], full_name="Other Nurse")
    return {
        "med": med,
        "nurse": login_as("nurse@test.example"),
        "other": login_as("other.nurse@test.example"),
        "admin2": login_as("second.admin@test.example"),
    }


def _request(nurse, med_id, qty=40, **extra):
    r = nurse.post("/api/v1/order-requests", json={"resource_id": med_id, "quantity": qty, **extra})
    assert r.status_code == 201, r.text
    return r.json()


def _titles(c, unread_only=True):
    return [n["title"] for n in c.get("/api/v1/notifications", params={"unread_only": unread_only}).json()]


def test_request_approve_creates_order_and_delivery(client, world, setup):
    nurse, med = setup["nurse"], setup["med"]
    req = _request(nurse, med["id"], note="for the weekend")
    assert req["status"] == "SUBMITTED" and req["location_id"] == world["ward"] and req["requested_by_name"] == "Ward Nurse"
    # Admins are notified (both), and it shows in the attention counts.
    assert any("Order request: 40" in t for t in _titles(client))
    assert any("Order request: 40" in t for t in _titles(setup["admin2"]))
    assert client.get("/api/v1/dashboard/attention").json()["submitted_requests"] == 1

    # A local user cannot approve; an admin can, with a supplier that has a current offer.
    assert nurse.post(f"/api/v1/order-requests/{req['id']}/approve",
                      json={"version": req["version"], "supplier_id": world["supplier"]}).status_code == 403
    r = client.post(f"/api/v1/order-requests/{req['id']}/approve",
                    json={"version": req["version"], "supplier_id": world["supplier"], "quantity": 50})
    assert r.status_code == 200, r.text
    done = r.json()
    assert done["status"] == "APPROVED" and done["reviewed_by_name"] == "Test Admin" and done["purchase_order_id"]
    po = client.get(f"/api/v1/procurement/{done['purchase_order_id']}").json()
    assert po["items"][0]["quantity"] == 50 and po["items"][0]["destination_location_id"] == world["ward"]
    assert float(po["items"][0]["unit_price"]) == 2.40
    deliveries = nurse.get("/api/v1/deliveries").json()
    assert [d["quantity"] for d in deliveries] == [50]  # the nurse sees the expected delivery to the ward
    assert any(t.startswith("Approved:") and "from 40 to 50" in t for t in _titles(nurse))
    assert client.get("/api/v1/dashboard/attention").json()["submitted_requests"] == 0

    # Decided requests cannot change again.
    again = client.post(f"/api/v1/order-requests/{req['id']}/reject", json={"version": done["version"], "review_note": "not needed"})
    assert again.status_code == 409


def test_reject_cancel_scope_and_versions(client, world, setup):
    nurse, other, med = setup["nurse"], setup["other"], setup["med"]
    req = _request(nurse, med["id"])
    # Another location's user does not see it at all.
    assert other.get(f"/api/v1/order-requests/{req['id']}").status_code == 404
    assert other.get("/api/v1/order-requests").json() == []
    assert other.post("/api/v1/order-requests", json={"resource_id": med["id"], "quantity": 1,
                                                      "location_id": world["ward"]}).status_code == 404
    # Reject needs a reason; a stale version is refused.
    assert client.post(f"/api/v1/order-requests/{req['id']}/reject", json={"version": req["version"]}).status_code == 422
    assert client.post(f"/api/v1/order-requests/{req['id']}/reject",
                       json={"version": req["version"] + 1, "review_note": "too much"}).status_code == 409
    r = client.post(f"/api/v1/order-requests/{req['id']}/reject", json={"version": req["version"], "review_note": "too much"})
    assert r.status_code == 200 and r.json()["status"] == "REJECTED"
    assert any(t.startswith("Rejected:") for t in _titles(nurse))

    # Cancel: only the requester, only while waiting.
    req2 = _request(nurse, med["id"], qty=5)
    assert client.post(f"/api/v1/order-requests/{req2['id']}/cancel", json={"version": req2["version"]}).status_code == 403
    r = nurse.post(f"/api/v1/order-requests/{req2['id']}/cancel", json={"version": req2["version"]})
    assert r.status_code == 200 and r.json()["status"] == "CANCELLED"
    # Admins: the "new request" notice is marked read, and a "cancelled" notice arrives (same link).
    link = f"/requests?id={req2['id']}"
    for admin in (client, setup["admin2"]):
        items = admin.get("/api/v1/notifications").json()
        new = [n for n in items if n["type"] == "ORDER_REQUEST" and n["link"] == link]
        cancelled = [n for n in items if n["type"] == "REQUEST_CANCELLED" and n["link"] == link]
        assert len(new) == 1 and new[0]["read_at"] is not None
        assert len(cancelled) == 1 and cancelled[0]["read_at"] is None
        assert cancelled[0]["title"] == f"Request #{req2['id']} cancelled by Ward Nurse"
    assert "cancelled by" not in " ".join(_titles(nurse))
    assert nurse.post(f"/api/v1/order-requests/{req2['id']}/cancel", json={"version": r.json()["version"]}).status_code == 409

    # Approve needs a supplier with a current offer.
    req3 = _request(nurse, med["id"], qty=3)
    from app.core.database import get_sessionmaker
    from app.models import Supplier

    with get_sessionmaker()() as s:
        s.add(Supplier(name="No Offer Ltd", tax_id="999"))
        s.commit()
        no_offer = s.query(Supplier).filter_by(name="No Offer Ltd").one().id
    assert client.post(f"/api/v1/order-requests/{req3['id']}/approve",
                       json={"version": req3["version"], "supplier_id": no_offer}).status_code == 422


def test_concurrent_double_approve_creates_one_order(client, world, setup):
    req = _request(setup["nurse"], setup["med"]["id"])
    admins = [client, setup["admin2"]]
    barrier = threading.Barrier(2)
    results = [None, None]

    def approve(i):
        barrier.wait()
        results[i] = admins[i].post(f"/api/v1/order-requests/{req['id']}/approve",
                                    json={"version": req["version"], "supplier_id": world["supplier"]}).status_code

    threads = [threading.Thread(target=approve, args=(i,)) for i in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(results) == [200, 409]
    assert len(client.get("/api/v1/procurement").json()) == 1


def test_notifications_for_alerts_and_read_state(client, world, setup):
    from app.core.database import get_sessionmaker
    from app.models import Alert
    from app.models.enums import AlertSeverity, AlertSource, AlertType
    from app.services import alert_service

    nurse, other = setup["nurse"], setup["other"]
    with get_sessionmaker()() as s:
        alert, is_new = alert_service._upsert(  # noqa: SLF001
            s, "test:fanout", resource_id=setup["med"]["id"], location_id=world["ward"], alert_type=AlertType.LOW_STOCK,
            severity=AlertSeverity.HIGH, title="Low stock test", source=AlertSource.RULE)
        s.commit()
        assert is_new
        alert_id = alert.id
        # Seen again: no new notification.
        alert_service._upsert(s, "test:fanout", title="Low stock test", source=AlertSource.RULE)  # noqa: SLF001
        s.commit()
        assert s.get(Alert, alert_id) is not None

    for c in (client, setup["admin2"], nurse):
        assert _titles(c).count("High alert: Low stock test") == 1
    assert "High alert: Low stock test" not in _titles(other)  # other location

    items = nurse.get("/api/v1/notifications").json()
    n = next(i for i in items if i["title"] == "High alert: Low stock test")
    assert n["link"] == f"/alerts?tab=alerts&id={alert_id}"
    before = nurse.get("/api/v1/notifications/unread-count").json()["unread"]
    assert nurse.post(f"/api/v1/notifications/{n['id']}/read").json()["read_at"]
    assert nurse.get("/api/v1/notifications/unread-count").json()["unread"] == before - 1
    assert other.post(f"/api/v1/notifications/{n['id']}/read").status_code == 404  # not theirs
    assert nurse.post("/api/v1/notifications/read-all").json() == {"unread": 0}
    assert nurse.get("/api/v1/notifications/unread-count").json()["unread"] == 0


def _alert_and_rec(world, med_id, *, rec_status=None, safety=None, qty=60):
    """An alert at the ward and (optionally) a recommendation for the same resource there."""
    from datetime import date, datetime, timedelta, timezone

    from app.core.database import get_sessionmaker
    from app.models import Alert, Recommendation
    from app.models.enums import AlertSeverity, AlertStatus, AlertType, RecommendationStatus, RecommendationType

    with get_sessionmaker()() as s:
        a = Alert(alert_type=AlertType.LOW_STOCK, severity=AlertSeverity.HIGH, status=AlertStatus.OPEN,
                  title="Paracetamol low at Ward A", fingerprint=f"tmpl-{rec_status}-{safety}", resource_id=med_id,
                  location_id=world["ward"])
        s.add(a)
        if rec_status is not None:
            s.add(Recommendation(
                resource_id=med_id, destination_location_id=world["ward"], supplier_id=world["supplier"],
                recommendation_type=RecommendationType.PURCHASE, suggested_quantity=qty, safety_stock=safety,
                order_by=date.today() + timedelta(days=3), status=RecommendationStatus(rec_status),
                model_name="test", model_version="1", is_simulated=True, request_id=f"req-{rec_status}",
                generated_at=datetime.now(timezone.utc)))
        s.commit()
        return a.id


def test_order_request_template_from_alert(client, world, setup):
    nurse, other, med = setup["nurse"], setup["other"], setup["med"]
    # No recommendation: quantity left to the user.
    bare = _alert_and_rec(world, med["id"])
    t = nurse.get("/api/v1/order-requests/template", params={"alert_id": bare}).json()
    assert t["quantity"] is None and t["quantity_basis"] is None and t["existing_request_id"] is None
    assert t["note"] == f"From alert #{bare}: Paracetamol low at Ward A" and t["location_id"] == world["ward"]
    assert "unit_price" not in t and "supplier_id" not in t  # no prices or suppliers for local users
    assert other.get("/api/v1/order-requests/template", params={"alert_id": bare}).status_code == 404

    # A rejected recommendation still provides the safety stock: safety 25 - usable 0 = 25.
    with_safety = _alert_and_rec(world, med["id"], rec_status="REJECTED", safety=25)
    t = nurse.get("/api/v1/order-requests/template", params={"alert_id": with_safety}).json()
    assert (t["quantity"], t["quantity_basis"]) == (None, None)  # rejected ones do not count
    alert_id = _alert_and_rec(world, med["id"], rec_status="PENDING", safety=25, qty=60)
    t = nurse.get("/api/v1/order-requests/template", params={"alert_id": alert_id}).json()
    assert (t["quantity"], t["quantity_basis"]) == (60, "recommendation") and t["needed_by"]

    # Sending it links the request to the alert; the alert then shows the open request.
    r = nurse.post("/api/v1/order-requests", json={"resource_id": med["id"], "quantity": t["quantity"],
                                                   "needed_by": t["needed_by"], "note": t["note"], "alert_id": alert_id})
    assert r.status_code == 201 and r.json()["alert_id"] == alert_id
    shown = next(a for a in nurse.get("/api/v1/alerts").json() if a["id"] == alert_id)
    assert shown["open_request_id"] == r.json()["id"]
    assert nurse.get("/api/v1/order-requests/template", params={"alert_id": alert_id}).json()["existing_request_id"] == r.json()["id"]
    # An alert of another resource cannot be attached.
    from tests.helpers import create_equipment

    eq = create_equipment(client)
    bad = nurse.post("/api/v1/order-requests", json={"resource_id": eq["id"], "quantity": 1, "alert_id": alert_id})
    assert bad.status_code == 422


def test_template_falls_back_to_safety_stock(client, world, setup):
    nurse, med = setup["nurse"], setup["med"]
    from datetime import date, datetime, timezone

    from app.core.database import get_sessionmaker
    from app.models import Recommendation
    from app.models.enums import RecommendationStatus, RecommendationType

    alert_id = _alert_and_rec(world, med["id"])
    with get_sessionmaker()() as s:  # an accepted (already ordered) one: no proposal left, but its safety stock counts
        s.add(Recommendation(
            resource_id=med["id"], destination_location_id=world["ward"], supplier_id=world["supplier"],
            recommendation_type=RecommendationType.PURCHASE, suggested_quantity=5, safety_stock=25,
            order_by=date.today(), status=RecommendationStatus.ACCEPTED, model_name="t", model_version="1",
            is_simulated=True, request_id="acc", generated_at=datetime.now(timezone.utc)))
        s.commit()
    t = nurse.get("/api/v1/order-requests/template", params={"alert_id": alert_id}).json()
    assert (t["quantity"], t["quantity_basis"]) == (25, "safety_stock")
