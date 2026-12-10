"""The planning cutoff: the last COMPLETED day, in the institution's time zone (APP_TIMEZONE).

Agreed with the ML side (10.12.2026): history ends on the cutoff day, forecast day 0 is the day after it (today),
and stock is taken at the same cutoff. A partial today is never sent as a full day of consumption.
"""

from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from app.core.config import get_settings


def local_today(now: datetime | None = None) -> date:
    tz = ZoneInfo(get_settings().app_timezone)
    return (now.astimezone(tz) if now is not None else datetime.now(tz)).date()


def planning_cutoff(now: datetime | None = None) -> date:
    return local_today(now) - timedelta(days=1)
