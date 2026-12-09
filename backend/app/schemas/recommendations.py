from datetime import date, datetime
from typing import Any

from pydantic import BaseModel, Field

from app.models.enums import ForecastFrequency, RecommendationStatus, RecommendationType
from app.models.recommendation import Recommendation
from app.schemas.alerts import AlertBrief, AlertRead
from app.schemas.procurement import PurchaseOrderRead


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


class AcceptResult(BaseModel):
    recommendation: RecommendationRead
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
    recommendations: list[RecommendationRead]
    alerts: list[AlertRead]


class AlternativeBrief(BaseModel):
    id: int
    status: RecommendationStatus
    recommendation_type: RecommendationType
    suggested_quantity: int
    generated_at: datetime
    is_newer: bool


RecommendationRead.model_rebuild()
