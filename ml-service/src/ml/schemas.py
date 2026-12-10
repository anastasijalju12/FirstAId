from datetime import date
from typing import Literal
from pydantic import BaseModel, Field


class HistoricalObservation(BaseModel):
    date: date
    quantity: float = Field(ge=0)


class Series(BaseModel):
    resource_id: int | None = None
    category_code: str | None = None
    aggregation_level: Literal["PRODUCT", "CATEGORY"]
    measurement_type: Literal["CONSUMPTION"]
    unit: str
    source: str


class ForecastRequest(BaseModel):
    schema_version: Literal["1.0"]
    request_id: str
    frequency: Literal["DAILY"]
    series: Series
    location_id: int | None = None

    historical_observations: list[HistoricalObservation]

    forecast_horizons: list[int] = Field(
        min_length=1
    )

    context: dict | None = None
    inventory: dict | None = None
    metadata: dict = Field(default_factory=dict)