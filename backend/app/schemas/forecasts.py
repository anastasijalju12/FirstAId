import datetime as dt
from typing import Any

from pydantic import BaseModel, Field, field_validator, model_validator

from app.models.enums import ForecastFrequency
from app.schemas.common import ORMModel


# History sent to the ML service for a forecast: up to this many days before the cutoff, or all there is. The 2.0
# calibration backtests the model on it (at most 30 windows of lead-time length, half of them to tune the bias
# correction); with 90 days a 5-day lead time left only 6 errors for the safety stock (it needs 10).
FORECAST_HISTORY_DAYS = 365


class ForecastGenerateRequest(BaseModel):
    resource_id: int | None = Field(default=None, description="Product-level forecast.")
    category_code: str | None = Field(
        default=None,
        max_length=16,
        description="Category-level forecast (ATC prefix); used when resource_id is not given.",
    )
    location_id: int | None = Field(default=None, description="NULL = all locations aggregated.")
    horizons: list[int] = Field(default_factory=lambda: [7, 14, 30], min_length=1, max_length=10)
    history_days: int = Field(default=FORECAST_HISTORY_DAYS, ge=7, le=730)
    frequency: ForecastFrequency = ForecastFrequency.DAILY

    @model_validator(mode="after")
    def _series(self) -> "ForecastGenerateRequest":
        if (self.resource_id is None) == (self.category_code is None):
            raise ValueError("give exactly one of resource_id or category_code")
        return self

    @field_validator("horizons")
    @classmethod
    def _h(cls, v: list[int]) -> list[int]:
        if any(h <= 0 or h > 365 for h in v) or len(set(v)) != len(v):
            raise ValueError("horizons must be distinct integers in 1..365")
        return sorted(v)


class ForecastRead(ORMModel):
    id: int
    resource_id: int | None
    location_id: int | None
    category_code: str | None
    aggregation_level: str
    frequency: ForecastFrequency
    horizon_days: int
    forecast_date: dt.date
    predicted_quantity: float
    lower_bound: float | None
    upper_bound: float | None
    model_name: str
    model_version: str
    is_simulated: bool
    request_id: str
    generated_at: dt.datetime


class ForecastPointRead(BaseModel):
    horizon_days: int
    predicted_quantity: float
    lower_bound: float | None
    upper_bound: float | None


class ForecastRun(BaseModel):
    """All horizons of one ML forecast call."""

    request_id: str
    resource_id: int | None
    location_id: int | None
    category_code: str | None
    aggregation_level: str
    frequency: ForecastFrequency
    forecast_date: dt.date
    model_name: str
    model_version: str
    is_simulated: bool
    generated_at: dt.datetime
    points: list[ForecastPointRead]
    # ML contract v2 (null for 1.0 runs)
    schema_version: str = "1.0"
    as_of_date: dt.date | None = None
    daily_forecast: list[float] | None = None
    raw_daily_forecast: list[float] | None = None
    calibration: dict[str, Any] | None = None
    planning_policy: dict[str, Any] | None = None
    lead_time_days: int | None = None
    warnings: list[str] = Field(default_factory=list)


class HistoryPoint(BaseModel):
    date: dt.date
    quantity: float


class ForecastGenerateResult(BaseModel):
    run: ForecastRun
    history: list[HistoryPoint] = Field(description="The observations sent to the ML component.")


class ResourceForecastView(BaseModel):
    resource_id: int
    location_id: int | None
    unit: str
    history: list[HistoryPoint]
    latest_run: ForecastRun | None
