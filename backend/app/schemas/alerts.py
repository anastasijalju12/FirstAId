from datetime import datetime

from pydantic import BaseModel, Field

from app.models.alert import Alert
from app.models.enums import AlertSeverity, AlertSource, AlertStatus, AlertType


class RecommendationBrief(BaseModel):
    """An open proposed action for the same resource and location as an alert."""

    id: int
    recommendation_type: str
    status: str
    suggested_quantity: int
    unit: str
    supplier_name: str | None
    source_location_name: str | None
    is_simulated: bool


class AlertBrief(BaseModel):
    """An unresolved alert for the same resource and (destination) location as a recommendation."""

    id: int
    alert_type: AlertType
    severity: AlertSeverity
    status: AlertStatus
    title: str


class AlertRead(BaseModel):
    version: int = 1
    open_request_id: int | None = None  # an order request for this resource here is waiting for approval
    id: int
    resource_id: int | None
    resource_name: str | None
    location_id: int | None
    location_name: str | None
    alert_type: AlertType
    severity: AlertSeverity
    title: str
    description: str | None
    status: AlertStatus
    source: AlertSource
    is_simulated: bool
    created_at: datetime
    updated_at: datetime
    resolved_at: datetime | None
    status_changed_by_name: str | None = None  # who last acknowledged/resolved it (None: the rules or nobody)
    suggested_actions: list[RecommendationBrief] = Field(
        default_factory=list,
        description="Open recommendations (pending, modified or accepted) for this resource at this location.",
    )

    @classmethod
    def from_model(cls, a: Alert) -> "AlertRead":
        return cls(
            id=a.id,
            version=a.version,
            resource_id=a.resource_id,
            resource_name=a.resource.name if a.resource else None,
            location_id=a.location_id,
            location_name=a.location.name if a.location else None,
            alert_type=a.alert_type,
            severity=a.severity,
            title=a.title,
            description=a.description,
            status=a.status,
            source=a.source,
            is_simulated=a.is_simulated,
            created_at=a.created_at,
            updated_at=a.updated_at,
            resolved_at=a.resolved_at,
            status_changed_by_name=a.status_changed_by.full_name if a.status_changed_by else None,
        )


class AlertUpdate(BaseModel):
    status: AlertStatus
    version: int | None = Field(default=None, description="The version you read; if it changed meanwhile, 409.")


class AlertEvaluationResult(BaseModel):
    created: int
    resolved: int
    open_total: int
