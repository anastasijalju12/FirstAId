from datetime import date, datetime

from sqlalchemy import CheckConstraint, Float, ForeignKey, Index, String
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base, utcnow
from app.models.enums import ForecastFrequency, db_enum


class Forecast(Base):
    """One forecast point (one horizon) of one ML run. Rows of the same run share request_id.

    The series is identified either by resource_id (product level) or by category_code
    (category level); location_id NULL means all locations aggregated.
    """

    __tablename__ = "forecasts"
    __table_args__ = (
        CheckConstraint("resource_id IS NOT NULL OR category_code IS NOT NULL", name="series_identified"),
        CheckConstraint("horizon_days > 0", name="horizon_positive"),
        Index("ix_forecasts_resource_location_generated", "resource_id", "location_id", "generated_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    resource_id: Mapped[int | None] = mapped_column(ForeignKey("resources.id"))
    location_id: Mapped[int | None] = mapped_column(ForeignKey("locations.id"))
    category_code: Mapped[str | None] = mapped_column(String(16), index=True)
    aggregation_level: Mapped[str] = mapped_column(String(16))
    frequency: Mapped[ForecastFrequency] = mapped_column(db_enum(ForecastFrequency, "forecast_frequency"))
    horizon_days: Mapped[int]
    forecast_date: Mapped[date]  # first day covered by the forecast (day after the last observation)
    predicted_quantity: Mapped[float] = mapped_column(Float)
    lower_bound: Mapped[float | None] = mapped_column(Float)
    upper_bound: Mapped[float | None] = mapped_column(Float)
    model_name: Mapped[str] = mapped_column(String(100))
    model_version: Mapped[str] = mapped_column(String(50))
    is_simulated: Mapped[bool]
    request_id: Mapped[str] = mapped_column(String(64), index=True)
    generated_at: Mapped[datetime]
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    forecast_run_id: Mapped[int | None] = mapped_column(ForeignKey("forecast_runs.id"), index=True)


class ForecastRunRecord(Base):
    """One ML forecast call, kept whole (ML contract v2): the daily series, its calibration, the policy and cutoff
    it was made for, warnings and the model. The `forecasts` rows (one per horizon) point to it. Runs are never
    mixed: an optimization uses exactly one run per location."""

    __tablename__ = "forecast_runs"
    __table_args__ = (
        Index("ix_forecast_runs_scope", "resource_id", "location_id", "as_of_date"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    request_id: Mapped[str] = mapped_column(String(64), unique=True)
    schema_version: Mapped[str] = mapped_column(String(8))
    resource_id: Mapped[int | None] = mapped_column(ForeignKey("resources.id"))
    location_id: Mapped[int | None] = mapped_column(ForeignKey("locations.id"))
    category_code: Mapped[str | None] = mapped_column(String(16))
    aggregation_level: Mapped[str] = mapped_column(String(16))
    frequency: Mapped[ForecastFrequency] = mapped_column(db_enum(ForecastFrequency, "forecast_frequency"))
    as_of_date: Mapped[date]  # the cutoff: last day of history
    forecast_date: Mapped[date]  # as_of_date + 1: day 0 of the daily series
    daily_forecast: Mapped[list | None] = mapped_column(JSONB)
    raw_daily_forecast: Mapped[list | None] = mapped_column(JSONB)
    calibration: Mapped[dict | None] = mapped_column(JSONB)
    planning_policy: Mapped[dict | None] = mapped_column(JSONB)  # the policy sent (null = forecast only)
    lead_time_days: Mapped[int | None]  # the lead time sent
    warnings: Mapped[list | None] = mapped_column(JSONB)
    response_metadata: Mapped[dict | None] = mapped_column(JSONB)
    model_name: Mapped[str] = mapped_column(String(100))
    model_version: Mapped[str] = mapped_column(String(50))
    is_simulated: Mapped[bool]
    generated_at: Mapped[datetime]
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
