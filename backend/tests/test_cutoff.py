"""Planning cutoff (agreed with the ML side, 10.12.2026): the ML gets completed days only; stock is taken at the
same cutoff (consumption recorded for today is added back, other movements count); open deliveries whose
expected date is not after the cutoff are flagged overdue."""

from datetime import timedelta

import pytest

from app.main import app
from app.api.deps import get_ml_client
from tests.helpers import TODAY, create_medicine, receive
from tests.test_acceptance import RecordingMock

API = "/api/v1"
YESTERDAY = TODAY - timedelta(days=1)


@pytest.fixture
def ml(client):
    mock = RecordingMock()
    app.dependency_overrides[get_ml_client] = lambda: mock
    yield mock
    app.dependency_overrides.pop(get_ml_client, None)


def consume(client, rid, loc, qty, day):
    r = client.post(f"{API}/inventory/consumption", json={"resource_id": rid, "location_id": loc, "quantity": qty,
                                                          "consumption_date": day.isoformat()})
    assert r.status_code == 201, r.text


def test_snapshot_and_history_at_the_cutoff(client, world, ml):
    med = create_medicine(client)
    rid, ward = med["id"], world["ward"]
    assert receive(client, rid, ward, 100, batch="B1").status_code == 201
    consume(client, rid, ward, 30, YESTERDAY)
    consume(client, rid, ward, 20, TODAY)  # partial today: not history, and added back to the snapshot
    late = client.post(f"{API}/deliveries", json={"supplier_id": world["supplier"], "resource_id": rid,
                                                  "destination_location_id": ward, "quantity": 40,
                                                  "expected_date": YESTERDAY.isoformat()})
    soon = client.post(f"{API}/deliveries", json={"supplier_id": world["supplier"], "resource_id": rid,
                                                  "destination_location_id": ward, "quantity": 15,
                                                  "expected_date": TODAY.isoformat()})
    assert late.status_code == 201 and soon.status_code == 201

    r = client.post(f"{API}/recommendations/generate", json={"resource_id": rid, "location_id": ward})
    assert r.status_code == 201, r.text
    fc, opt = ml.forecast_requests[-1], ml.optimization_requests[-1]
    assert fc.metadata["as_of_date"] == YESTERDAY.isoformat()
    assert fc.historical_observations[-1].date == YESTERDAY
    assert [o.quantity for o in fc.historical_observations] == [30.0]
    assert opt.as_of_date == YESTERDAY
    assert opt.inventory.current_stock == 70 and opt.inventory.available_stock == 70  # 100 - 30 (not - 20)
    assert [b.available_quantity for b in opt.batches] == [70]
    overdue = {d.quantity: d.overdue for d in opt.inventory.expected_deliveries}
    assert overdue == {40: True, 15: False}
    # The real balance is unchanged by planning.
    assert client.get(f"{API}/inventory/{rid}", params={"location_id": ward}).json()["total_quantity"] == 50
