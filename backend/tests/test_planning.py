"""Planning policies: resource defaults, location overrides, inheritance, nothing invented."""

from tests.helpers import create_equipment, create_medicine, receive

P = "/api/v1/planning-policies"


def test_inheritance_and_missing(client, world):
    med = create_medicine(client)
    r = client.get(f"{P}/effective", params={"resource_id": med["id"], "location_id": world["ward"]})
    assert r.status_code == 200, r.text
    eff = r.json()
    assert eff["complete"] is False
    assert eff["missing"] == ["criticality", "minimum_required_stock", "coverage_days", "lead_time_days"]
    assert eff["tracks_expiry"] is True and eff["supported"] is True

    r = client.put(P, json={"resource_id": med["id"], "criticality": "HIGH", "minimum_required_stock": 10,
                            "coverage_days": 7, "lead_time_days": 4, "lead_time_source": "INSTITUTION"})
    assert r.status_code == 200, r.text
    r = client.put(P, json={"resource_id": med["id"], "location_id": world["ward"], "minimum_required_stock": 25})
    assert r.status_code == 200, r.text

    eff = client.get(f"{P}/effective", params={"resource_id": med["id"], "location_id": world["ward"]}).json()
    assert eff["complete"] is True and eff["missing"] == []
    assert eff["minimum_required_stock"] == {"value": 25, "source": "LOCATION"}
    assert eff["criticality"] == {"value": "HIGH", "source": "RESOURCE"}
    assert eff["lead_time_source"] == "INSTITUTION"
    other = client.get(f"{P}/effective", params={"resource_id": med["id"], "location_id": world["ward_b"]}).json()
    assert other["minimum_required_stock"]["value"] == 10

    rows = client.get(P, params={"resource_id": med["id"]}).json()
    assert [r["location_id"] for r in rows] == [None, world["ward"]]


def test_validation_and_versions(client, world):
    med = create_medicine(client)
    r = client.put(P, json={"resource_id": med["id"], "lead_time_days": 4})
    assert r.status_code == 422  # a lead time must say where it comes from
    r = client.put(P, json={"resource_id": med["id"], "coverage_days": 31})
    assert r.status_code == 422
    saved = client.put(P, json={"resource_id": med["id"], "criticality": "LOW"}).json()
    r = client.put(P, json={"resource_id": med["id"], "criticality": "MEDIUM", "version": saved["version"]})
    assert r.status_code == 200
    r = client.put(P, json={"resource_id": med["id"], "criticality": "HIGH", "version": saved["version"]})
    assert r.status_code == 409  # someone else saved in between
    assert client.delete(f"{P}/{saved['id']}").status_code == 204


def test_equipment_is_not_planned(client, world):
    eq = create_equipment(client)
    eff = client.get(f"{P}/effective", params={"resource_id": eq["id"], "location_id": world["ward"]}).json()
    assert eff["supported"] is False and eff["complete"] is False and eff["missing"] == []
    r = client.put(P, json={"resource_id": eq["id"], "criticality": "LOW"})
    assert r.status_code == 422


def test_supplier_lead_time_estimate_is_labelled(client, world):
    med = create_medicine(client)
    est = client.get(f"{P}/lead-time-estimate", params={"resource_id": med["id"]}).json()
    assert est["lead_time_days"] is None
    client.post("/api/v1/supplier-offers", json={"supplier_id": world["supplier"], "resource_id": med["id"],
                                                 "unit_price": 1, "lead_time_days": 5, "minimum_order_quantity": 1})
    est = client.get(f"{P}/lead-time-estimate", params={"resource_id": med["id"]}).json()
    assert est["lead_time_days"] == 5
    client.put(P, json={"resource_id": med["id"], "lead_time_days": 5, "lead_time_source": "SUPPLIER_OFFER_ESTIMATE"})
    eff = client.get(f"{P}/effective", params={"resource_id": med["id"], "location_id": world["ward"]}).json()
    assert any("supplier offers" in w for w in eff["warnings"])


def test_overview_and_admin_only(client, world, make_user, login_as):
    med = create_medicine(client)
    assert receive(client, med["id"], world["ward"], 10, batch="B1").status_code == 201
    rows = client.get(f"{P}/overview").json()
    assert [(r["resource_id"], r["location_id"]) for r in rows] == [(med["id"], world["ward"])]
    make_user("nurse@test.example", role="LOCAL_USER", location_id=world["ward"])
    assert login_as("nurse@test.example").get(f"{P}/overview").status_code == 403
