from datetime import date, datetime
from typing import Any

from pydantic import BaseModel

from app.models.enums import JobStatus, JobTrigger
from app.models.job_run import JobRun


class JobRunRead(BaseModel):
    id: int
    job_name: str
    trigger: JobTrigger
    run_date: date
    status: JobStatus
    attempts: int
    started_at: datetime
    finished_at: datetime | None
    summary: dict[str, Any] | None

    @classmethod
    def from_model(cls, j: JobRun) -> "JobRunRead":
        return cls(
            id=j.id, job_name=j.job_name, trigger=j.trigger, run_date=j.run_date, status=j.status,
            attempts=j.attempts, started_at=j.started_at, finished_at=j.finished_at, summary=j.summary,
        )


class RefreshStatus(BaseModel):
    daily_enabled: bool
    daily_time: str
    timezone: str
    next_scheduled_at: datetime | None
    running: bool
    last_scheduled_run: JobRunRead | None
    last_run: JobRunRead | None
