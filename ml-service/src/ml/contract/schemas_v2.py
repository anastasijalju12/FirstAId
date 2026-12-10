"""Request schemas of contract 2.0. Unknown fields are ignored (a newer backend may send more); null means unknown,
never 0."""

from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

Criticality = Literal["LOW", "MEDIUM", "HIGH", "CRITICAL"]


class _In(BaseModel):
    model_config = ConfigDict(extra="ignore")


class Observation(_In):
    date: date
    quantity: float = Field(ge=0)


class Series(_In):
    resource_id: int | None = None
    category_code: str | None = None
    aggregation_level: Literal["PRODUCT", "CATEGORY"]
    measurement_type: Literal["CONSUMPTION"] = "CONSUMPTION"
    unit: str
    source: str = "INVENTORY_HISTORY"


class ExpectedDelivery(_In):
    delivery_id: int | None = None
    supplier_id: int | None = None
    expected_date: date
    quantity: float = Field(gt=0)
    status: str | None = None
    overdue: bool = False


class Inventory(_In):
    current_stock: float = Field(ge=0)
    reserved_stock: float = Field(default=0, ge=0)
    available_stock: float = Field(ge=0)
    lead_time_days: int | None = None
    expected_deliveries: list[ExpectedDelivery] = Field(default_factory=list)


class PlanningPolicy(_In):
    criticality: Criticality
    minimum_required_stock: float = Field(ge=0)
    coverage_days: int = Field(ge=1, le=30)
    tracks_expiry: bool
    lead_time_source: str | None = None


class ForecastRequestV2(_In):
    schema_version: Literal["2.0"]
    request_id: str
    frequency: Literal["DAILY"]
    series: Series
    location_id: int | None = None
    historical_observations: list[Observation]
    forecast_horizons: list[int] = Field(min_length=1)
    context: dict | None = None
    inventory: Inventory | None = None
    metadata: dict = Field(default_factory=dict)
    as_of_date: date
    planning_policy: PlanningPolicy | None = None


class Batch(_In):
    batch_id: int
    batch_number: str | None = None
    expiry_date: date | None = None
    available_quantity: float = Field(ge=0)


class SafetyStockDetails(_In):
    safety_stock: float
    statistical_stock: float | None = None
    service_level: float
    sample_size: int
    method: str
    limited_data: bool


class Calibration(_In):
    alpha: float
    historical_bias: float
    backtesting_windows: int
    lead_time_days: int
    criticality: Criticality
    minimum_required_stock: float
    safety_stock: float = Field(ge=0)
    reorder_point: float
    safety_stock_details: SafetyStockDetails


class ForecastUsed(_In):
    frequency: Literal["DAILY"] = "DAILY"
    forecast_date: date
    points: list[dict] = Field(default_factory=list)
    model: dict | None = None
    request_id: str | None = None
    daily_forecast: list[float] | None = None
    calibration: Calibration | None = None


class Resource(_In):
    resource_id: int
    name: str
    category: str
    unit: str
    category_code: str | None = None


class Location(_In):
    location_id: int
    name: str | None = None


class OtherLocation(_In):
    location_id: int
    name: str | None = None
    available_stock: float = Field(ge=0)
    forecast_date: date | None = None
    daily_forecast: list[float] | None = None
    safety_stock: float | None = Field(default=None, ge=0)
    forecast_request_id: str | None = None
    batches: list[Batch] | None = None
    expected_deliveries: list[ExpectedDelivery] | None = None


class OptimizationRequestV2(_In):
    schema_version: Literal["2.0"]
    request_id: str
    as_of_date: date
    resource: Resource
    location: Location
    forecast: ForecastUsed
    inventory: Inventory
    batches: list[Batch] = Field(default_factory=list)
    supplier_offers: list[dict] = Field(default_factory=list)  # deprecated in 2.0, ignored
    other_locations: list[OtherLocation] = Field(default_factory=list)
    metadata: dict = Field(default_factory=dict)
    planning_policy: PlanningPolicy | None = None
