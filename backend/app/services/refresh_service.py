"""Refresh all recommendations: forecast + optimize for every active resource at every location that has stock
or movement history, in two passes (all forecasts at one cutoff first, then every optimization), reusing
recommendation_service.optimize (so the usual supersede rules apply).

Runs are recorded in job_runs. Two guards keep runs from overlapping or repeating:
* a PostgreSQL session-level advisory lock, held for the whole run (by manual and daily runs alike), so two
  processes or workers never refresh at the same time;
* a partial unique index on (job_name, run_date) for SCHEDULED runs, so the daily run happens at most once per day.

The daily run is started by app.services.scheduler; a manual run by POST /recommendations/refresh-all.
"""

import asyncio
import logging
import time
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from typing import Iterator
from zoneinfo import ZoneInfo

from sqlalchemy import select, text, union
from sqlalchemy.exc import IntegrityError

from app.core.config import get_settings
from app.core.database import get_engine, get_sessionmaker, utcnow
from app.core.errors import ConflictError
from app.integrations.ml_client import MLClient
from app.models import InventoryBalance, JobRun, Location, Resource, StockMovement
from app.models.enums import JobStatus, JobTrigger, NotificationType, ResourceCategory
from app.schemas.jobs import JobRunRead, RefreshStatus
from app.schemas.forecasts import ForecastGenerateRequest
from app.schemas.recommendations import OptimizeRequest
from app.services import alert_service, forecast_service, notification_service, recommendation_service
from app.services.cutoff import planning_cutoff

log = logging.getLogger(__name__)

JOB_NAME = "refresh_all_recommendations"
LOCK_KEY = 4_172_026_001  # arbitrary, unique to this job
MAX_DAILY_ATTEMPTS = 3
MAX_LISTED_FAILURES = 20


class RefreshAlreadyRunning(ConflictError):
    pass


# ---------------------------------------------------------------- time helpers


def local_now() -> datetime:
    return datetime.now(ZoneInfo(get_settings().app_timezone))


def due_time(day: date) -> datetime:
    s = get_settings()
    h, m = s.daily_refresh_hour_minute
    return datetime(day.year, day.month, day.day, h, m, tzinfo=ZoneInfo(s.app_timezone))


def is_due(now: datetime) -> bool:
    """The daily run is due from DAILY_REFRESH_TIME (local) until the end of that day."""
    return now >= due_time(now.date())


def next_scheduled_at(now: datetime) -> datetime:
    today = due_time(now.date())
    return today if now < today else due_time(now.date() + timedelta(days=1))


# ---------------------------------------------------------------- guards


@contextmanager
def advisory_lock() -> Iterator[bool]:
    """Try to take the job's advisory lock on a dedicated connection; yields whether it was acquired."""
    conn = get_engine().connect()
    try:
        got = bool(conn.execute(text("SELECT pg_try_advisory_lock(:k)"), {"k": LOCK_KEY}).scalar())
        conn.commit()
        try:
            yield got
        finally:
            if got:
                conn.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": LOCK_KEY})
                conn.commit()
    finally:
        conn.close()


def is_running() -> bool:
    with advisory_lock() as got:
        return not got


# ---------------------------------------------------------------- the work


def candidate_pairs() -> list[tuple[int, int]]:
    """(resource, location) pairs worth planning: active consumable resource (reusable equipment is not planned by
    the ML component), and stock rows or movements at that location."""
    with get_sessionmaker()() as db:
        seen = union(
            select(InventoryBalance.resource_id, InventoryBalance.location_id),
            select(StockMovement.resource_id, StockMovement.location_id),
        ).subquery()
        rows = db.execute(
            select(seen.c.resource_id, seen.c.location_id)
            .join(Resource, Resource.id == seen.c.resource_id)
            .join(Location, Location.id == seen.c.location_id)
            .where(Resource.is_active.is_(True), Resource.category != ResourceCategory.MEDICAL_EQUIPMENT)
            .order_by(seen.c.resource_id, seen.c.location_id)
        ).all()
    return [(r, loc) for r, loc in rows]


async def refresh_all(ml: MLClient, *, as_of: date) -> dict:
    """Two passes, every pair in its own session and transaction; one failing pair never stops the others.

    1. Forecast every pair at the same cutoff (so each optimization can use its donors' forecasts of that day).
    2. Optimize every pair whose forecast succeeded, reusing those forecasts (no second model call)."""
    started = time.monotonic()
    pairs = candidate_pairs()
    created = alerts = forecasts = 0
    failures: list[dict] = []
    SessionLocal = get_sessionmaker()

    def fail(db, stage: str, resource_id: int, location_id: int, exc: Exception) -> None:
        db.rollback()
        log.warning("Refresh %s failed for resource %s at location %s: %s", stage, resource_id, location_id, exc)
        failures.append({
            "stage": stage,
            "resource_id": resource_id,
            "resource_name": db.get(Resource, resource_id).name,
            "location_id": location_id,
            "location_name": db.get(Location, location_id).name,
            "error": str(exc)[:300],
        })

    forecast_ok = []
    for resource_id, location_id in pairs:
        with SessionLocal() as db:
            try:
                await forecast_service.generate_forecast(
                    db, ml, ForecastGenerateRequest(resource_id=resource_id, location_id=location_id), as_of=as_of
                )
                forecasts += 1
                forecast_ok.append((resource_id, location_id))
            except Exception as exc:  # noqa: BLE001 - recorded and reported, the run goes on
                fail(db, "forecast", resource_id, location_id, exc)
    forecast_seconds = round(time.monotonic() - started, 2)

    for resource_id, location_id in forecast_ok:
        with SessionLocal() as db:
            try:
                result = await recommendation_service.optimize(
                    db, ml, OptimizeRequest(resource_id=resource_id, location_id=location_id),
                    as_of=as_of, forecasts_ready=True,
                )
                created += len(result.recommendations)
                alerts += len(result.alerts)
            except Exception as exc:  # noqa: BLE001 - recorded and reported, the run goes on
                fail(db, "optimize", resource_id, location_id, exc)
    with SessionLocal() as db:
        try:
            alert_service.evaluate_rules(db)
        except Exception:  # pragma: no cover - derived data, logged only
            db.rollback()
            log.exception("Alert rule evaluation after refresh failed")
    return {
        "pairs_total": len(pairs),
        "processed": len(pairs) - len(failures),
        "failed": len(failures),
        "recommendations_created": created,
        "alerts_raised": alerts,
        "forecasts_made": forecasts,
        "as_of_date": as_of.isoformat(),
        "failures": failures[:MAX_LISTED_FAILURES],
        "forecast_seconds": forecast_seconds,
        "duration_seconds": round(time.monotonic() - started, 2),
        "is_simulated": ml.is_simulated,
    }


# ---------------------------------------------------------------- job runs


def _start_row(trigger: JobTrigger, run_date: date, *, simulated: bool = False) -> int | None:
    """Create (or, for a failed daily run, re-open) the job_runs row. None = nothing to do. Caller holds the lock.

    A daily run made by the mock does not count as done once the real ML service is configured: it is re-opened, so
    the simulated forecasts, recommendations and alerts are replaced the same day (e.g. a first start with -MockML,
    then a normal start)."""
    with get_sessionmaker()() as db:
        if trigger == JobTrigger.SCHEDULED:
            row = db.scalars(
                select(JobRun).where(
                    JobRun.job_name == JOB_NAME, JobRun.trigger == JobTrigger.SCHEDULED, JobRun.run_date == run_date
                )
            ).one_or_none()
            if row is not None:
                made_by_mock = bool((row.summary or {}).get("is_simulated"))
                if row.status in (JobStatus.SUCCEEDED, JobStatus.PARTIAL) and not (made_by_mock and not simulated):
                    return None  # today's run is done
                if row.status in (JobStatus.SUCCEEDED, JobStatus.PARTIAL):
                    log.info("Today's daily run was made by the mock ML; running it again with the real ML service")
                    row.attempts = 0
                # FAILED, or RUNNING left behind by a crashed process (we hold the lock, so nobody runs it).
                if row.attempts >= MAX_DAILY_ATTEMPTS:
                    return None
                row.attempts += 1
                row.status = JobStatus.RUNNING
                row.started_at = utcnow()
                row.finished_at = None
                db.commit()
                return row.id
        row = JobRun(job_name=JOB_NAME, trigger=trigger, run_date=run_date, status=JobStatus.RUNNING)
        db.add(row)
        try:
            db.commit()
        except IntegrityError:  # another process recorded today's scheduled run first
            db.rollback()
            return None
        return row.id


def _finish_row(job_id: int, status: JobStatus, summary: dict) -> JobRunRead:
    with get_sessionmaker()() as db:
        row = db.get(JobRun, job_id)
        row.status = status
        row.summary = summary
        row.finished_at = utcnow()
        created = summary.get("recommendations_created", 0)
        if created:  # one notification per run, stored with the run's result
            kind = "Daily" if row.trigger == JobTrigger.SCHEDULED else "Manual"
            notification_service.notify(
                db, notification_service.admin_ids(db), NotificationType.NEW_RECOMMENDATIONS,
                f"{kind} refresh: {created} new recommendation(s)",
                body=f"{summary.get('processed', 0)} resource/location pairs checked"
                     + (f", {summary['failed']} failed" if summary.get("failed") else "") + ".",
                link="/alerts?tab=recommendations", skip_actor=False,
            )
        db.commit()
        return JobRunRead.from_model(row)


async def run(ml: MLClient, trigger: JobTrigger, *, now: datetime | None = None) -> JobRunRead | None:
    """Run the job once. Manual: raises RefreshAlreadyRunning if a run is in progress. Scheduled: returns None when
    there is nothing to do (already done today, running elsewhere, or out of retries)."""
    now = now or local_now()
    with advisory_lock() as got:
        if not got:
            if trigger == JobTrigger.MANUAL:
                raise RefreshAlreadyRunning("A refresh of all recommendations is already running; try again shortly")
            return None
        job_id = _start_row(trigger, now.date(), simulated=ml.is_simulated)
        if job_id is None:
            return None
        log.info("Refresh all recommendations started (%s, %s)", trigger.value, now.isoformat())
        try:
            summary = await refresh_all(ml, as_of=planning_cutoff(now))
            status = JobStatus.PARTIAL if summary["failed"] else JobStatus.SUCCEEDED
        except Exception as exc:  # noqa: BLE001
            log.exception("Refresh all recommendations failed")
            summary, status = {"error": str(exc)[:500]}, JobStatus.FAILED
        result = _finish_row(job_id, status, summary)
        log.info("Refresh all recommendations finished: %s %s", status.value, summary)
        return result


def run_blocking(ml: MLClient, trigger: JobTrigger, *, now: datetime | None = None) -> JobRunRead | None:
    """For a worker thread: the database work is synchronous, so the run must not block the server's event loop."""
    return asyncio.run(run(ml, trigger, now=now))


def status() -> RefreshStatus:
    s = get_settings()
    with get_sessionmaker()() as db:
        def latest(*conds):
            row = db.scalars(
                select(JobRun).where(JobRun.job_name == JOB_NAME, *conds)
                .order_by(JobRun.started_at.desc(), JobRun.id.desc()).limit(1)
            ).first()
            return JobRunRead.from_model(row) if row else None

        last_scheduled = latest(JobRun.trigger == JobTrigger.SCHEDULED)
        last = latest()
    now = local_now()
    nxt = None
    if s.daily_refresh_enabled:
        done_today = (
            last_scheduled is not None and last_scheduled.run_date == now.date()
            and last_scheduled.status in (JobStatus.SUCCEEDED, JobStatus.PARTIAL)
        )
        nxt = due_time(now.date() + timedelta(days=1)) if done_today else max(now, due_time(now.date()))
    return RefreshStatus(
        daily_enabled=s.daily_refresh_enabled,
        daily_time=s.daily_refresh_time,
        timezone=s.app_timezone,
        next_scheduled_at=nxt,
        running=is_running(),
        last_scheduled_run=last_scheduled,
        last_run=last,
    )
