from tests.helpers import create_equipment, create_medicine


def test_create_medicine_and_equipment(client, world):
    med = create_medicine(client)
    assert med["category"] == "MEDICINE"
    assert med["medicine"]["active_ingredient"] == "Paracetamol"
    assert med["medical_equipment"] is None
    assert med["category_code"] == "N02BE01"
    eq = create_equipment(client)
    assert eq["medical_equipment"]["model"] == "IP-1"
    assert eq["medicine"] is None


def test_category_specific_details_are_validated(client, world):
    r = client.post(
        "/api/v1/resources",
        json={"name": "X", "code": "X1", "category": "MEDICINE", "unit": "pcs"},
    )
    assert r.status_code == 422
    r = client.post(
        "/api/v1/resources",
        json={
            "name": "X", "code": "X1", "category": "MEDICAL_EQUIPMENT", "unit": "pcs",
            "medical_equipment": {"manufacturer": "A", "model": "B"},
            "medicine": {"active_ingredient": "a", "strength": "1", "pharmaceutical_form": "t"},
        },
    )
    assert r.status_code == 422


def test_duplicate_code_is_conflict(client, world):
    create_medicine(client, code="DUP")
    r = client.post(
        "/api/v1/resources",
        json={"name": "Other", "code": "DUP", "category": "MEDICAL_EQUIPMENT", "unit": "pcs",
              "medical_equipment": {"manufacturer": "A", "model": "B"}},
    )
    assert r.status_code == 409


def test_update_filter_and_deactivate(client, world):
    med = create_medicine(client)
    create_equipment(client)
    r = client.put(f"/api/v1/resources/{med['id']}", json={"name": "Paracetamol 500 mg tabs",
                                                           "medicine": {"active_ingredient": "Paracetamol",
                                                                        "strength": "500 mg",
                                                                        "pharmaceutical_form": "Tablet",
                                                                        "atc_code": "N02BE01"}})
    assert r.status_code == 200 and r.json()["name"] == "Paracetamol 500 mg tabs"
    r = client.put(f"/api/v1/resources/{med['id']}", json={"medical_equipment": {"manufacturer": "A", "model": "B"}})
    assert r.status_code == 422

    r = client.get("/api/v1/resources", params={"category": "MEDICAL_EQUIPMENT"})
    assert [x["code"] for x in r.json()] == ["EQ-1"]
    assert r.headers["X-Total-Count"] == "1"
    r = client.get("/api/v1/resources", params={"name": "parac"})
    assert len(r.json()) == 1

    r = client.delete(f"/api/v1/resources/{med['id']}")
    assert r.status_code == 200 and r.json()["is_active"] is False
    assert len(client.get("/api/v1/resources", params={"is_active": True}).json()) == 1
    assert client.get(f"/api/v1/resources/{med['id']}").status_code == 200  # still exists
    assert client.get("/api/v1/resources/9999").status_code == 404


def test_locations(client, world):
    r = client.post("/api/v1/locations", json={"organization_id": world["org"], "name": "ICU",
                                               "location_type": "WARD"})
    assert r.status_code == 201
    assert client.get(f"/api/v1/locations/{r.json()['id']}").json()["name"] == "ICU"
    assert len(client.get("/api/v1/locations").json()) == 4
    dup = client.post("/api/v1/locations", json={"organization_id": world["org"], "name": "ICU",
                                                 "location_type": "WARD"})
    assert dup.status_code == 409
    assert client.post("/api/v1/locations", json={"organization_id": 999, "name": "Z",
                                                  "location_type": "WARD"}).status_code == 404
    assert client.get("/api/v1/locations/999").status_code == 404


def test_activate_after_deactivate(client, world):
    med = create_medicine(client)
    assert client.delete(f"/api/v1/resources/{med['id']}").json()["is_active"] is False
    assert client.get("/api/v1/resources", params={"is_active": True}).json() == []
    r = client.post(f"/api/v1/resources/{med['id']}/activate")
    assert r.status_code == 200 and r.json()["is_active"] is True
    assert [x["id"] for x in client.get("/api/v1/resources", params={"is_active": True}).json()] == [med["id"]]
    assert client.post("/api/v1/resources/999/activate").status_code == 404
