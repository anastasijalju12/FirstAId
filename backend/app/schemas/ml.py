"""Backend <-> ML component contract (schema_version 1.0 and 2.0). See docs/ML_CONTRACT.md.

Version 2.0 keeps every 1.0 field and adds the planning policy, the planning cutoff, the daily forecast with its
calibration, donor forecasts for transfers, and purchase proposals without a supplier (the user picks one).

The contract is model-agnostic: it carries data and context, never assumptions about the algorithm.
Optional fields use null for "unknown"; null is never the same as 0.
"""

import datetime as dt
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.models.enums import (
    AlertSeverity,
    Criticality,
    LeadTimeSource,
    AlertType,
    DeliveryStatus,
    ForecastFrequency,
    RecommendationType,
    ResourceCategory,
)

SCHEMA_VERSION = "1.0"
SCHEMA_V2 = "2.0"
SUPPORTED_SCHEMA_VERSIONS = ("1.0", "2.0")

ML_ALERT_TYPES = {AlertType.PREDICTED_SHORTAGE, AlertType.DEMAND_SPIKE, AlertType.EXCESS_STOCK,
                  AlertType.INSUFFICIENT_CAPACITY}


class _Contract(BaseModel):
    # Unknown fields from a newer ML version are ignored, not rejected.
    model_config = ConfigDict(extra="ignore")


class ModelInfo(_Contract):
    name: str = Field(min_length=1, max_length=100)
    version: str = Field(min_length=1, max_length=50)
    is_simulated: bool = Field(default=False, description="True when the output is not a real model (mock).")


# ---------------------------------------------------------------- forecasting


class SeriesDescriptor(_Contract):
    resource_id: int | None = Field(description="NULL for a category-level series.")
    category_code: str | None = Field(description="e.g. ATC code; NULL if no category classification.")
    aggregation_level: Literal["PRODUCT", "CATEGORY"]
    measurement_type: Literal["CONSUMPTION"] = "CONSUMPTION"
    unit: str
    source: Literal["INVENTORY_HISTORY"] = "INVENTORY_HISTORY"

    @model_validator(mode="after")
    def _identified(self) -> "SeriesDescriptor":
        if self.resource_id is None and self.category_code is None:
            raise ValueError("series needs resource_id or category_code")
        if self.aggregation_level == "PRODUCT" and self.resource_id is None:
            raise ValueError("PRODUCT series needs resource_id")
        return self


class Observation(_Contract):
    date: dt.date = Field(description="Start of the period (the day for DAILY, the Monday for WEEKLY).")
    quantity: float = Field(ge=0)


class ForecastContext(_Contract):
    """All optional. NULL = unknown/not provided."""

    seasonal_factors: dict[str, Any] | None = None
    epidemiological_factors: dict[str, Any] | None = None
    patient_count: int | None = None
    planned_interventions: list[dict[str, Any]] | None = None


class ExpectedDeliveryInfo(_Contract):
    delivery_id: int | None = None
    supplier_id: int | None = None
    expected_date: dt.date
    quantity: int = Field(gt=0)
    status: DeliveryStatus
    overdue: bool = Field(
        default=False,
        description="Still open although expected_date <= as_of_date. Not to be counted as arriving (agreed 10.12.2026).",
    )


class InventorySnapshot(_Contract):
    current_stock: int = Field(
        ge=0,
        description="Physical stock (includes reserved) at the end of the cutoff day plus non-consumption movements "
                    "recorded since; consumption after the cutoff is not subtracted (forecast day 0 covers it).",
    )
    reserved_stock: int = Field(ge=0)
    available_stock: int = Field(ge=0, description="current_stock - reserved_stock")
    lead_time_days: int | None = Field(description="Shortest current supplier lead time; NULL if unknown.")
    expected_deliveries: list[ExpectedDeliveryInfo] = Field(
        default_factory=list, description="Open (not received/cancelled) deliveries. NOT physical stock."
    )


class PlanningPolicyInfo(_Contract):
    """v2: the institution's planning policy for this resource at this location (all fields known, or the whole
    object is null and the request is forecast-only)."""

    criticality: Criticality
    minimum_required_stock: int = Field(ge=0)
    coverage_days: int = Field(ge=1, le=30)
    tracks_expiry: bool
    lead_time_source: LeadTimeSource | None = Field(
        default=None, description="Where inventory.lead_time_days comes from (informational)."
    )


# Fields that exist only in schema_version 2.0; a 1.0 request is sent without them.
V2_FORECAST_REQUEST_FIELDS = {"as_of_date", "planning_policy"}


class ForecastRequest(_Contract):
    schema_version: str = SCHEMA_VERSION
    request_id: str = Field(min_length=1, max_length=64)
    frequency: ForecastFrequency = ForecastFrequency.DAILY
    series: SeriesDescriptor
    location_id: int | None = Field(description="NULL = all locations aggregated.")
    historical_observations: list[Observation]
    forecast_horizons: list[int] = Field(min_length=1, description="Horizons in days, e.g. [7, 14, 30].")
    context: ForecastContext = Field(default_factory=ForecastContext)
    inventory: InventorySnapshot | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)
    # --- v2
    as_of_date: dt.date | None = Field(default=None, description="v2: the cutoff; history ends on this day.")
    planning_policy: PlanningPolicyInfo | None = Field(
        default=None, description="v2: null = no complete policy, forecast only (calibration unavailable)."
    )

    def to_wire(self) -> dict[str, Any]:
        exclude = V2_FORECAST_REQUEST_FIELDS if self.schema_version == SCHEMA_VERSION else None
        return self.model_dump(mode="json", exclude=exclude)

    @field_validator("historical_observations")
    @classmethod
    def _time_ordered(cls, v: list[Observation]) -> list[Observation]:
        for a, b in zip(v, v[1:]):
            if b.date <= a.date:
                raise ValueError("historical_observations must be strictly increasing by date")
        return v

    @field_validator("forecast_horizons")
    @classmethod
    def _horizons(cls, v: list[int]) -> list[int]:
        if any(h <= 0 for h in v) or len(set(v)) != len(v):
            raise ValueError("forecast_horizons must be distinct positive integers")
        return sorted(v)


class ForecastPoint(_Contract):
    horizon_days: int = Field(gt=0)
    predicted_quantity: float = Field(ge=0, description="Total quantity over the next horizon_days.")
    lower_bound: float | None = Field(default=None, ge=0)
    upper_bound: float | None = Field(default=None, ge=0)

    @model_validator(mode="after")
    def _bounds(self) -> "ForecastPoint":
        if self.lower_bound is not None and self.lower_bound > self.predicted_quantity:
            raise ValueError("lower_bound must be <= predicted_quantity")
        if self.upper_bound is not None and self.upper_bound < self.predicted_quantity:
            raise ValueError("upper_bound must be >= predicted_quantity")
        return self


class ForecastSeriesEcho(_Contract):
    resource_id: int | None
    category_code: str | None
    aggregation_level: Literal["PRODUCT", "CATEGORY"]


class SafetyStockDetails(_Contract):
    safety_stock: float = Field(ge=0)
    statistical_stock: float | None = Field(default=None, ge=0)
    service_level: float = Field(gt=0, lt=1)
    sample_size: int = Field(ge=0)
    method: str
    limited_data: bool


class Calibration(_Contract):
    """v2: adaptive calibration of the forecast and the resulting safety stock (planning estimates, no guarantee)."""

    alpha: float = Field(ge=0, le=1)
    historical_bias: float
    backtesting_windows: int = Field(ge=0)
    lead_time_days: int = Field(ge=1, le=30)
    criticality: Criticality
    minimum_required_stock: float = Field(ge=0)
    safety_stock: float = Field(ge=0)
    reorder_point: float = Field(ge=0)
    safety_stock_details: SafetyStockDetails


class ForecastMetadataV2(_Contract):
    """v2: response metadata. daily_forecast[0] is the day after the cutoff."""

    forecast_date: dt.date
    daily_forecast: list[float] = Field(min_length=1)
    raw_daily_forecast: list[float] | None = None
    calibration: Calibration | None = None
    warnings: list[str] = Field(default_factory=list)

    @field_validator("daily_forecast", "raw_daily_forecast")
    @classmethod
    def _non_negative(cls, v: list[float] | None) -> list[float] | None:
        if v is not None and any(not (q >= 0) or q == float("inf") for q in v):
            raise ValueError("daily values must be finite and non-negative")
        return v


class ForecastResponse(_Contract):
    schema_version: str = SCHEMA_VERSION
    request_id: str
    series: ForecastSeriesEcho
    forecast: list[ForecastPoint] = Field(min_length=1)
    model: ModelInfo
    generated_at: dt.datetime
    metadata: dict[str, Any] = Field(default_factory=dict)


# --------------------------------------------------------------- optimization


class OptimizationResource(_Contract):
    resource_id: int
    name: str
    category: ResourceCategory
    unit: str
    category_code: str | None = None


class OptimizationLocation(_Contract):
    location_id: int
    name: str | None = None


class OptimizationForecast(_Contract):
    frequency: ForecastFrequency
    forecast_date: dt.date
    points: list[ForecastPoint] = Field(min_length=1)
    model: ModelInfo
    request_id: str | None = Field(default=None, description="request_id of the forecast run used.")
    # --- v2: the stored run's daily series and calibration (same cutoff and policy as the request)
    daily_forecast: list[float] | None = None
    calibration: Calibration | None = None


class BatchInfo(_Contract):
    batch_id: int
    batch_number: str
    expiry_date: dt.date | None
    available_quantity: int = Field(ge=0)


class SupplierOfferInfo(_Contract):
    offer_id: int | None = None
    supplier_id: int
    unit_price: float = Field(ge=0)
    available_quantity: int | None = Field(default=None, ge=0, description="NULL = not stated by supplier.")
    lead_time_days: int = Field(ge=0)
    minimum_order_quantity: int = Field(ge=1)


class OtherLocationStock(_Contract):
    location_id: int
    name: str | None = None
    available_stock: int = Field(ge=0)
    # --- v2: the donor's own forecast at the same cutoff and its stock; null = unknown (the ML skips the donor)
    forecast_date: dt.date | None = None
    daily_forecast: list[float] | None = None
    safety_stock: float | None = Field(default=None, ge=0)
    forecast_request_id: str | None = None
    batches: list["BatchInfo"] | None = None
    expected_deliveries: list[ExpectedDeliveryInfo] | None = None


V2_OTHER_LOCATION_FIELDS = {"forecast_date", "daily_forecast", "safety_stock", "forecast_request_id", "batches",
                            "expected_deliveries"}


class OptimizationRequest(_Contract):
    schema_version: str = SCHEMA_VERSION
    request_id: str = Field(min_length=1, max_length=64)
    as_of_date: dt.date
    resource: OptimizationResource
    location: OptimizationLocation
    forecast: OptimizationForecast
    inventory: InventorySnapshot
    batches: list[BatchInfo] = Field(default_factory=list, description="Empty for resources without batches.")
    supplier_offers: list[SupplierOfferInfo] = Field(default_factory=list)
    other_locations: list[OtherLocationStock] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)
    # --- v2 (supplier_offers is deprecated in 2.0 and sent empty)
    planning_policy: PlanningPolicyInfo | None = None
    # Backend-internal, never serialized: the policy's lead time, so the in-process mock can follow the policy also
    # under 1.0 (where planning_policy is not sent and inventory.lead_time_days is the shortest supplier offer).
    planning_lead_time_days: int | None = Field(default=None, exclude=True)

    def to_wire(self) -> dict[str, Any]:
        if self.schema_version != SCHEMA_VERSION:
            return self.model_dump(mode="json")
        return self.model_dump(mode="json", exclude={
            "planning_policy": True,
            "forecast": {"daily_forecast", "calibration"},
            "other_locations": {"__all__": V2_OTHER_LOCATION_FIELDS},
        })


class BatchQuantity(_Contract):
    batch_id: int
    quantity: int = Field(gt=0)


class OptimizationMetadataV2(_Contract):
    """v2: plan-level results. Risks and impacts are conditional on the forecast and on carrying out every action."""

    initial_risk: dict[str, Any] | None = None
    final_risk: dict[str, Any] | None = None
    expected_impact: dict[str, Any] | None = None
    warnings: list[str] = Field(default_factory=list)
    skipped_locations: list[dict[str, Any]] = Field(default_factory=list)
    reorder_point: float | None = None


class RecommendationProposal(_Contract):
    recommendation_type: RecommendationType
    resource_id: int
    destination_location_id: int
    source_location_id: int | None = None
    supplier_id: int | None = None
    suggested_quantity: int = Field(gt=0)
    safety_stock: int | None = Field(default=None, ge=0)
    order_by: dt.date | None = None
    reason: str | None = None
    expected_impact: dict[str, Any] | None = None

    @model_validator(mode="after")
    def _type_fields(self) -> "RecommendationProposal":
        # Whether a PURCHASE must name a supplier depends on the schema version (1.0: yes, 2.0: never; the user
        # chooses one): checked by the backend after parsing.
        if self.recommendation_type == RecommendationType.PURCHASE:
            if self.source_location_id is not None:
                raise ValueError("PURCHASE recommendation must not have source_location_id")
        else:
            if self.source_location_id is None:
                raise ValueError("TRANSFER recommendation needs source_location_id")
            if self.supplier_id is not None:
                raise ValueError("TRANSFER recommendation must not have supplier_id")
            if self.source_location_id == self.destination_location_id:
                raise ValueError("TRANSFER source and destination must differ")
        return self


class AlertProposal(_Contract):
    alert_type: AlertType
    severity: AlertSeverity
    resource_id: int | None = None
    location_id: int | None = None
    title: str = Field(min_length=1, max_length=300)
    description: str | None = None

    @field_validator("alert_type")
    @classmethod
    def _ml_types_only(cls, v: AlertType) -> AlertType:
        if v not in ML_ALERT_TYPES:
            raise ValueError(f"ML component may raise only {sorted(t.value for t in ML_ALERT_TYPES)}")
        return v


class OptimizationResponse(_Contract):
    schema_version: str = SCHEMA_VERSION
    request_id: str
    recommendations: list[RecommendationProposal] = Field(default_factory=list)
    alerts: list[AlertProposal] = Field(default_factory=list)
    model: ModelInfo
    generated_at: dt.datetime
    metadata: dict[str, Any] = Field(default_factory=dict)
