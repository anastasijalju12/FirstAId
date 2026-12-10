"""Refresh all recommendations (manual) and the daily scheduled run (idempotency, catch-up, retries, locking)."""

import asyncio
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError

from app.core.database import get_engine
from app.integrations.ml_client import get_ml_client
from app.integrations.mock_ml_client import MockMLClient
from app.main import app
from app.models import JobRun
from app.models.enums import JobStatus, JobTrigger
from app.services import refresh_service, scheduler
from tests.helpers import create_equipment, create_medicine, receive

TZ = ZoneInfo("Europe/Belgrade")


def consume(client, resource_id, location_id, qty, days_ago):
    r = client.post("/api/v1/inventory/consumption", json={
        "resource_id": resource_id, "location_id": location_id, "quantity": qty,
        "consumption_date": (datetime.now(TZ).date() - timedelta(days=days_ago)).isoformat()})
    assert r.status_code == 201, r.text


@pytest.fixture
def stocked(client, world):
    """An active medicine with stock at two locations, reusable equipment (not planned by the ML component) and an
    inactive resource with stock (both skipped)."""
    med = create_medicine(client)
    eq = create_equipment(client)
    old = create_medicine(client, code="MED-OLD", name="Old drug", atc="N02BE02")
    receive(client, med["id"], world["central"], 500, batch="C1")
    receive(client, med["id"], world["ward"], 50, batch="W1")
    receive(client, eq["id"], world["ward"], 2)
    receive(client, old["id"], world["ward"], 5, batch="O1")
    consume(client, med["id"], world["ward"], 9, 1)  # yesterday: the ML gets completed days only
    assert client.delete(f"/api/v1/resources/{old['id']}").status_code == 200
    client.post("/api/v1/supplier-offers", json={"supplier_id": world["supplier"], "resource_id": med["id"],
                                                 "unit_price": "5.00", "lead_time_days": 3, "available_quantity": 9999})
    return {"med": med, "eq": eq, "old": old}


class FailingFor(MockMLClient):
    """Mock ML that fails for one location."""

    def __init__(self, location_id):
        super().__init__()
        self.location_id = location_id

    async def optimize(self, request):
        if request.location.location_id == self.location_id:
            raise RuntimeError("optimizer unavailable for this resource")
        return await super().optimize(request)


def at(hour, minute=0, days=0):
    d = datetime.now(TZ).date() + timedelta(days=days)
    return datetime(d.year, d.month, d.day, hour, minute, tzinfo=TZ)


def runs(db):
    db.expire_all()
    return db.scalars(select(JobRun).order_by(JobRun.id)).all()


def test_manual_refresh_all(client, stocked, world, db):
    assert refresh_service.candidate_pairs() == [
        (stocked["med"]["id"], world["central"]), (stocked["med"]["id"], world["ward"]),
    ]
    r = client.post("/api/v1/recommendations/refresh-all")
    assert r.status_code == 200, r.text
    job = r.json()
    assert job["trigger"] == "MANUAL" and job["status"] == "SUCCEEDED"
    s = job["summary"]
    assert (s["pairs_total"], s["processed"], s["failed"]) == (2, 2, 0)
    assert s["recommendations_created"] >= 1 and s["is_simulated"] is True
    recs = client.get("/api/v1/recommendations", params={"open_only": True}).json()
    assert len(recs) == s["recommendations_created"]

    # One notification per run for the admins (not one per recommendation).
    notes = [n for n in client.get("/api/v1/notifications").json() if n["type"] == "NEW_RECOMMENDATIONS"]
    assert [n["title"] for n in notes] == [f"Manual refresh: {s['recommendations_created']} new recommendation(s)"]
    # Running again supersedes the PENDING proposals of the first run (same rule as "Get recommendations")...
    again = client.post("/api/v1/recommendations/refresh-all").json()
    superseded = client.get("/api/v1/recommendations", params={"status": "SUPERSEDED"}).json()
    assert len(superseded) == s["recommendations_created"]
    assert again["summary"]["recommendations_created"] == s["recommendations_created"]
    # ...but a recommendation a person edited survives the next refresh.
    open_now = client.get("/api/v1/recommendations", params={"open_only": True}).json()
    edited = open_now[0]
    assert client.patch(f"/api/v1/recommendations/{edited['id']}",
                        json={"suggested_quantity": edited["suggested_quantity"] + 1}).status_code == 200
    client.post("/api/v1/recommendations/refresh-all")
    kept = client.get(f"/api/v1/recommendations/{edited['id']}").json()
    assert kept["status"] == "MODIFIED" and kept["alternatives"] and kept["alternatives"][0]["is_newer"]

    st = client.get("/api/v1/recommendations/refresh-all/status").json()
    assert st["last_run"]["id"] == again["id"] + 1 and st["last_scheduled_run"] is None and st["running"] is False
    assert st["daily_enabled"] is False and st["next_scheduled_at"] is None  # disabled in tests


def test_one_failing_pair_does_not_stop_the_rest(client, stocked, world):
    app.dependency_overrides[get_ml_client] = lambda: FailingFor(world["central"])
    try:
        job = client.post("/api/v1/recommendations/refresh-all").json()
    finally:
        app.dependency_overrides.pop(get_ml_client, None)
    assert job["status"] == "PARTIAL"
    s = job["summary"]
    assert (s["pairs_total"], s["processed"], s["failed"]) == (2, 1, 1)
    assert s["failures"][0]["location_id"] == world["central"]
    assert "optimizer unavailable" in s["failures"][0]["error"]


def test_daily_run_once_per_day_with_catch_up(client, stocked, db):
    ml = MockMLClient()
    # Before 06:00 nothing is due.
    assert not refresh_service.is_due(at(5, 59))
    # Started at 10:00 with no run today: the catch-up runs it.
    assert refresh_service.is_due(at(10))
    first = asyncio.run(refresh_service.run(ml, JobTrigger.SCHEDULED, now=at(10)))
    assert first.status == JobStatus.SUCCEEDED and first.trigger == JobTrigger.SCHEDULED
    # Later checks the same day (or after a restart) do nothing.
    assert asyncio.run(refresh_service.run(ml, JobTrigger.SCHEDULED, now=at(10, 5))) is None
    assert asyncio.run(refresh_service.run(ml, JobTrigger.SCHEDULED, now=at(23, 59))) is None
    # A manual refresh in between does not count as the daily run and does not block it.
    assert asyncio.run(refresh_service.run(ml, JobTrigger.MANUAL, now=at(11))).trigger == JobTrigger.MANUAL
    # The next day runs again.
    nxt = asyncio.run(refresh_service.run(ml, JobTrigger.SCHEDULED, now=at(6, 0, days=1)))
    assert nxt is not None and nxt.run_date == at(6, days=1).date()
    assert [(r.trigger, r.run_date) for r in runs(db)] == [
        (JobTrigger.SCHEDULED, at(10).date()), (JobTrigger.MANUAL, at(10).date()),
        (JobTrigger.SCHEDULED, at(6, days=1).date()),
    ]
    # The database itself refuses a second scheduled row for the same day.
    db.add(JobRun(job_name=refresh_service.JOB_NAME, trigger=JobTrigger.SCHEDULED, run_date=at(10).date(),
                  status=JobStatus.RUNNING))
    with pytest.raises(IntegrityError):
        db.commit()
    db.rollback()


def test_scheduler_tick_uses_local_time(client, stocked, db, monkeypatch):
    monkeypatch.setattr(refresh_service, "local_now", lambda: at(5, 30))
    asyncio.run(scheduler.tick())
    assert runs(db) == []
    monkeypatch.setattr(refresh_service, "local_now", lambda: at(6, 0))
    asyncio.run(scheduler.tick())
    asyncio.run(scheduler.tick())
    assert [(r.trigger, r.status) for r in runs(db)] == [(JobTrigger.SCHEDULED, JobStatus.SUCCEEDED)]


def test_failed_daily_run_is_retried_then_given_up(client, stocked, db, monkeypatch):
    ml = MockMLClient()

    def broken():
        raise RuntimeError("database unavailable")

    monkeypatch.setattr(refresh_service, "candidate_pairs", broken)
    for attempt in range(1, refresh_service.MAX_DAILY_ATTEMPTS + 1):
        res = asyncio.run(refresh_service.run(ml, JobTrigger.SCHEDULED, now=at(7)))
        assert res.status == JobStatus.FAILED and res.attempts == attempt
        assert "database unavailable" in res.summary["error"]
    assert asyncio.run(refresh_service.run(ml, JobTrigger.SCHEDULED, now=at(8))) is None  # out of retries
    assert len(runs(db)) == 1


def test_failed_daily_run_succeeds_on_retry(client, stocked, db, monkeypatch):
    ml = MockMLClient()
    real = refresh_service.candidate_pairs
    monkeypatch.setattr(refresh_service, "candidate_pairs", lambda: (_ for _ in ()).throw(RuntimeError("blip")))
    assert asyncio.run(refresh_service.run(ml, JobTrigger.SCHEDULED, now=at(7))).status == JobStatus.FAILED
    monkeypatch.setattr(refresh_service, "candidate_pairs", real)
    res = asyncio.run(refresh_service.run(ml, JobTrigger.SCHEDULED, now=at(7, 5)))
    assert res.status == JobStatus.SUCCEEDED and res.attempts == 2
    assert len(runs(db)) == 1


def test_lock_prevents_overlapping_runs(client, stocked, db):
    """Another process holding the advisory lock = a refresh in progress elsewhere."""
    other = get_engine().connect()
    try:
        assert other.execute(text("SELECT pg_try_advisory_lock(:k)"), {"k": refresh_service.LOCK_KEY}).scalar()
        r = client.post("/api/v1/recommendations/refresh-all")
        assert r.status_code == 409 and "already running" in r.json()["detail"]
        assert asyncio.run(refresh_service.run(MockMLClient(), JobTrigger.SCHEDULED, now=at(9))) is None
        assert client.get("/api/v1/recommendations/refresh-all/status").json()["running"] is True
    finally:
        other.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": refresh_service.LOCK_KEY})
        other.close()
    assert runs(db) == []
    assert client.get("/api/v1/recommendations/refresh-all/status").json()["running"] is False


def test_next_scheduled_time(monkeypatch):
    assert refresh_service.next_scheduled_at(at(5)) == at(6)
    assert refresh_service.next_scheduled_at(at(6, 1)) == at(6, days=1)
