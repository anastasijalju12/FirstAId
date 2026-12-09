from datetime import date, datetime
from typing import Any

from sqlalchemy import Index, String, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base, utcnow
from app.models.enums import JobStatus, JobTrigger, db_enum


class JobRun(Base):
    """One run of a background job. A scheduled job runs at most once per local calendar day: the partial unique
    index on (job_name, run_date) for SCHEDULED runs is the database-level guard against a double run."""

    __tablename__ = "job_runs"
    __table_args__ = (
        Index(
            "uq_job_runs_scheduled_per_day",
            "job_name",
            "run_date",
            unique=True,
            postgresql_where=text("trigger = 'SCHEDULED'"),
        ),
        Index("ix_job_runs_job_started", "job_name", "started_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    job_name: Mapped[str] = mapped_column(String(64))
    trigger: Mapped[JobTrigger] = mapped_column(db_enum(JobTrigger, "job_trigger"))
    run_date: Mapped[date]  # local date (APP_TIMEZONE) the run belongs to
    status: Mapped[JobStatus] = mapped_column(db_enum(JobStatus, "job_status"))
    attempts: Mapped[int] = mapped_column(default=1)
    started_at: Mapped[datetime] = mapped_column(default=utcnow)
    finished_at: Mapped[datetime | None]
    summary: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
