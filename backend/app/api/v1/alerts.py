from fastapi import APIRouter, Depends, Query, Response

from app.api.auth import CurrentUser, Principal, require_admin, require_own_location, scope_location
from app.api.deps import DB, Limit, Offset, set_total
from app.core.errors import PermissionDeniedError
from app.models import Alert
from app.models.enums import AlertSeverity, AlertStatus, AlertType
from app.schemas.alerts import AlertEvaluationResult, AlertRead, AlertUpdate
from app.services import alert_service

router = APIRouter(prefix="/alerts", tags=["alerts"])


def for_user(user: Principal, alerts: list[AlertRead]) -> list[AlertRead]:
    """Local users do not see recommendations, so suggested actions are left out."""
    return alerts if user.is_admin else [a.model_copy(update={"suggested_actions": []}) for a in alerts]


@router.get("", response_model=list[AlertRead])
def list_alerts(
    db: DB,
    user: CurrentUser,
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
        location_id=scope_location(user, location_id),
        limit=limit,
        offset=offset,
    )
    set_total(response, total)
    return for_user(user, items)


@router.patch("/{alert_id}", response_model=AlertRead)
def update_alert(alert_id: int, data: AlertUpdate, db: DB, user: CurrentUser):
    """OPEN -> ACKNOWLEDGED -> RESOLVED; OPEN -> RESOLVED and ACKNOWLEDGED -> OPEN (unacknowledge) also allowed.
    RESOLVED is final. Local users: only alerts of their location, and only acknowledge / unacknowledge."""
    if not user.is_admin:
        alert = db.get(Alert, alert_id)
        require_own_location(user, alert.location_id if alert else None, f"Alert {alert_id}")
        if data.status == AlertStatus.RESOLVED:
            raise PermissionDeniedError("Only an admin can resolve an alert")
    return for_user(user, [alert_service.update_status(db, alert_id, data)])[0]


@router.post("/evaluate", response_model=AlertEvaluationResult, dependencies=[Depends(require_admin)])
def evaluate_alerts(db: DB):
    """Re-check rule-based alerts (expiry, delivery delays, stock below safety stock).
    Also runs automatically after every stock/delivery change."""
    return alert_service.evaluate_rules(db)
