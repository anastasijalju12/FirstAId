from datetime import datetime

from pydantic import BaseModel

from app.models.alert import Alert
from app.models.enums import AlertSeverity, AlertSource, AlertStatus, AlertType


class AlertRead(BaseModel):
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

    @classmethod
    def from_model(cls, a: Alert) -> "AlertRead":
        return cls(
            id=a.id,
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
        )


class AlertUpdate(BaseModel):
    status: AlertStatus


class AlertEvaluationResult(BaseModel):
    created: int
    resolved: int
    open_total: int
