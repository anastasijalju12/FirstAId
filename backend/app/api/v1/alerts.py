from fastapi import APIRouter, Query, Response

from app.api.deps import DB, Limit, Offset, set_total
from app.models.enums import AlertSeverity, AlertStatus, AlertType
from app.schemas.alerts import AlertEvaluationResult, AlertRead, AlertUpdate
from app.services import alert_service

router = APIRouter(prefix="/alerts", tags=["alerts"])


@router.get("", response_model=list[AlertRead])
def list_alerts(
    db: DB,
    response: Response,
    status_: AlertStatus | None = Query(default=None, alias="status"),
    unresolved_only: bool = False,
    alert_type: AlertType | None = None,
    severity: AlertSeverity | None = None,
    resource_id: int | None = None,
    location_id: int | None = None,
    limit: Limit = 100,
    offset: Offset = 0,
):
    items, total = alert_service.list_alerts(
        db,
        status=status_,
        unresolved_only=unresolved_only,
        alert_type=alert_type,
        severity=severity,
        resource_id=resource_id,
        location_id=location_id,
        limit=limit,
        offset=offset,
    )
    set_total(response, total)
    return items


@router.patch("/{alert_id}", response_model=AlertRead)
def update_alert(alert_id: int, data: AlertUpdate, db: DB):
    """OPEN -> ACKNOWLEDGED -> RESOLVED; OPEN -> RESOLVED and ACKNOWLEDGED -> OPEN (unacknowledge) also allowed.
    RESOLVED is final."""
    return alert_service.update_status(db, alert_id, data)


@router.post("/evaluate", response_model=AlertEvaluationResult)
def evaluate_alerts(db: DB):
    """Re-check rule-based alerts (expiry, delivery delays, stock below safety stock).
    Also runs automatically after every stock/delivery change."""
    return alert_service.evaluate_rules(db)
