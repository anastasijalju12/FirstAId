"""Background loop that runs the daily refresh (no Celery: one asyncio task in the FastAPI lifespan).

Every check asks "is it past DAILY_REFRESH_TIME today and has today's run not completed?". That also covers the
catch-up: if the backend was not running at 06:00, the first check after it starts runs the job. The job itself is
guarded by an advisory lock and a unique row per day, so several workers or restarts cannot run it twice.
"""

import asyncio
import logging

from app.core.config import get_settings
from app.integrations.ml_client import build_ml_client
from app.models.enums import JobTrigger
from app.services import refresh_service

log = logging.getLogger(__name__)

CHECK_INTERVAL_SECONDS = 300


async def tick() -> None:
    now = refresh_service.local_now()
    if refresh_service.is_due(now):
        await asyncio.to_thread(refresh_service.run_blocking, build_ml_client(get_settings()), JobTrigger.SCHEDULED, now=now)


async def daily_loop() -> None:
    log.info("Daily refresh scheduled at %s (%s)", get_settings().daily_refresh_time, get_settings().app_timezone)
    while True:
        try:
            await tick()
        except asyncio.CancelledError:
            raise
        except Exception:  # pragma: no cover - keep the loop alive
            log.exception("Daily refresh check failed")
        now = refresh_service.local_now()
        until_due = (refresh_service.next_scheduled_at(now) - now).total_seconds()
        await asyncio.sleep(max(1.0, min(CHECK_INTERVAL_SECONDS, until_due)))
