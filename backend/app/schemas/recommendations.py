from datetime import date, datetime
from typing import Any

from pydantic import BaseModel, Field

from app.models.enums import ForecastFrequency, RecommendationStatus, RecommendationType
from app.models.recommendation import Recommendation
from app.schemas.alerts import AlertBrief, AlertRead
from app.schemas.procurement import PurchaseOrderRead


class PlanSummary(BaseModel):
    """ML contract v2: plan-level results of one optimization run. Risks and impacts are conditional estimates (they
    assume the forecast and that every action of the plan is carried out), not guarantees."""

    warnings: list[str] = Field(default_factory=list)
    initial_risk: dict[str, Any] | None = None
    final_risk: dict[str, Any] | None = None
    expected_impact: dict[str, Any] | None = None
    skipped_locations: list[dict[str, Any]] = Field(default_factory=list)
    reorder_point: float | None = None

    @classmethod
    def from_metadata(cls, meta) -> "PlanSummary":
        return cls(**meta.model_dump(include=set(cls.model_fields)))


class RecommendationRead(BaseModel):
    version: int = 1
    id: int
    resource_id: int
    resource_name: str
    unit: str
    recommendation_type: RecommendationType
    destination_location_id: int
    destination_location_name: str
    source_location_id: int | None
    source_location_name: str | None
    supplier_id: int | None
    supplier_name: str | None
    suggested_quantity: int
    safety_stock: int | None
    order_by: date | None
    reason: str | None
    expected_impact: dict[str, Any] | None
    status: RecommendationStatus
    original_values: dict[str, Any] | None
    decision_note: str | None
    model_name: str
    model_version: str
    is_simulated: bool
    request_id: str
    generated_at: datetime
    created_at: datetime
    updated_at: datetime
    purchase_order_id: int | None = None
    decided_by_name: str | None = None  # who last modified, accepted or rejected it
    plan_warning: str | None = Field(
        default=None, description="Set when another action of the same plan was rejected or changed: review this one."
    )
    plan: PlanSummary | None = Field(default=None, description="v2: the optimization run's plan-level results.")
    related_alerts: list[AlertBrief] = Field(
        default_factory=list, description="Unresolved alerts for this resource at the destination location."
    )
    alternatives: list["AlternativeBrief"] = Field(
        default_factory=list,
        description="Undecided recommendations of OTHER runs for the same resource and destination (e.g. an edited "
        "older proposal and a newer one). Accepting one supersedes the others.",
    )

    @classmethod
    def from_model(cls, r: Recommendation, purchase_order_id: int | None = None) -> "RecommendationRead":
        return cls(
            id=r.id,
            version=r.version,
            resource_id=r.resource_id,
            resource_name=r.resource.name,
            unit=r.resource.unit,
            recommendation_type=r.recommendation_type,
            destination_location_id=r.destination_location_id,
            destination_location_name=r.destination_location.name,
            source_location_id=r.source_location_id,
            source_location_name=r.source_location.name if r.source_location else None,
            supplier_id=r.supplier_id,
            supplier_name=r.supplier.name if r.supplier else None,
            suggested_quantity=r.suggested_quantity,
            safety_stock=r.safety_stock,
            order_by=r.order_by,
            reason=r.reason,
            expected_impact=r.expected_impact,
            status=r.status,
            original_values=r.original_values,
            decision_note=r.decision_note,
            model_name=r.model_name,
            model_version=r.model_version,
            is_simulated=r.is_simulated,
            request_id=r.request_id,
            generated_at=r.generated_at,
            created_at=r.created_at,
            updated_at=r.updated_at,
            purchase_order_id=purchase_order_id,
            decided_by_name=r.decided_by.full_name if r.decided_by else None,
            plan_warning=r.plan_warning,
        )


class RecommendationUpdate(BaseModel):
    """User modification of a PENDING/MODIFIED recommendation. Fields left out are unchanged."""

    suggested_quantity: int | None = Field(default=None, gt=0)
    supplier_id: int | None = Field(default=None, description="PURCHASE only.")
    source_location_id: int | None = Field(default=None, description="TRANSFER only.")
    destination_location_id: int | None = None
    order_by: date | None = None
    decision_note: str | None = None
    version: int | None = Field(default=None, description="The version you read; if it changed meanwhile, 409.")


class RecommendationDecision(BaseModel):
    note: str | None = None
    version: int | None = Field(default=None, description="The version you read; if it changed meanwhile, 409.")
    expected_date: date | None = Field(
        default=None, description="PURCHASE accept: expected delivery date (default: today + offer lead time)."
    )
    supplier_id: int | None = Field(
        default=None,
        description="PURCHASE accept: the supplier to order from. Required when the recommendation names none "
        "(ML contract v2 leaves the choice to the user); otherwise it replaces the proposed supplier.",
    )


class AcceptResult(BaseModel):
    recommendation: RecommendationRead
    warnings: list[str] = Field(default_factory=list)
    purchase_order: PurchaseOrderRead | None = Field(
        default=None, description="Created for PURCHASE. TRANSFER needs a manual /inventory/transfers call."
    )


class OptimizeRequest(BaseModel):
    resource_id: int
    location_id: int
    frequency: ForecastFrequency = ForecastFrequency.DAILY
    regenerate_forecast: bool = Field(
        default=False, description="Generate a fresh forecast first even if one exists."
    )


class OptimizeResult(BaseModel):
    request_id: str
    model_name: str
    model_version: str
    is_simulated: bool
    schema_version: str = "1.0"
    warnings: list[str] = Field(default_factory=list, description="v2: plan warnings, also when nothing is proposed.")
    plan: PlanSummary | None = None
    recommendations: list[RecommendationRead]
    alerts: list[AlertRead]


class PurchaseOption(BaseModel):
    """A current supplier offer for a PURCHASE recommendation, for choosing the supplier on acceptance."""

    supplier_id: int
    supplier_name: str
    unit_price: float
    lead_time_days: int
    minimum_order_quantity: int
    available_quantity: int | None
    estimated_cost: float
    fits_quantity: bool
    slower_than_plan: bool = Field(description="Lead time longer than the planning lead time the plan assumed.")


class AlternativeBrief(BaseModel):
    id: int
    status: RecommendationStatus
    recommendation_type: RecommendationType
    suggested_quantity: int
    generated_at: datetime
    is_newer: bool


RecommendationRead.model_rebuild()
