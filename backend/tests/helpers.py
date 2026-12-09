from datetime import date, timedelta

from fastapi.testclient import TestClient

TODAY = date.today()


def create_medicine(client: TestClient, code: str = "MED-1", name: str = "Paracetamol 500 mg", atc: str = "N02BE01"):
    r = client.post(
        "/api/v1/resources",
        json={
            "name": name,
            "code": code,
            "category": "MEDICINE",
            "unit": "packages",
            "medicine": {
                "active_ingredient": "Paracetamol",
                "strength": "500 mg",
                "pharmaceutical_form": "Tablet",
                "atc_code": atc,
            },
        },
    )
    assert r.status_code == 201, r.text
    return r.json()


def create_equipment(client: TestClient, code: str = "EQ-1", name: str = "Infusion pump"):
    r = client.post(
        "/api/v1/resources",
        json={
            "name": name,
            "code": code,
            "category": "MEDICAL_EQUIPMENT",
            "unit": "pieces",
            "medical_equipment": {"manufacturer": "ACME", "model": "IP-1", "equipment_status": "OPERATIONAL"},
        },
    )
    assert r.status_code == 201, r.text
    return r.json()


def receive(client, resource_id, location_id, qty, batch=None, expiry_days=365, **extra):
    body = {"resource_id": resource_id, "location_id": location_id, "quantity": qty, **extra}
    if batch is not None:
        body["batch_number"] = batch
        body["expiry_date"] = (TODAY + timedelta(days=expiry_days)).isoformat()
    return client.post("/api/v1/inventory/receipts", json=body)


def stock(client, resource_id, location_id=None) -> int:
    params = {"location_id": location_id} if location_id else {}
    r = client.get(f"/api/v1/inventory/{resource_id}", params=params)
    assert r.status_code == 200, r.text
    return r.json()["total_quantity"]
