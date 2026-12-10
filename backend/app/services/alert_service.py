"""Alerts: rule-based alerts raised by the backend and alerts proposed by the ML component.

Each alert has a fingerprint identifying its condition; at most one unresolved alert exists per
fingerprint. evaluate_rules() is idempotent: it creates alerts for new conditions, refreshes the text
of existing ones and auto-resolves RULE alerts whose condition no longer holds.
"""

from datetime import date, timedelta

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.context import acting_user_id
from app.core.database import utcnow
from app.services.lookup import check_version
from app.core.errors import ConflictError, NotFoundError
from app.models import Alert, Batch, ExpectedDelivery, InventoryBalance, Location, Recommendation, Resource
from app.models.enums import (
    OPEN_DELIVERY_STATUSES,
    AlertSeverity,
    AlertSource,
    AlertStatus,
    AlertType,
    DeliveryStatus,
    RecommendationStatus,
)
from app.schemas.alerts import AlertEvaluationResult, AlertRead, AlertUpdate
from app.schemas.ml import AlertProposal
from app.services import inventory_service, links, notification_service

UNRESOLVED = (AlertStatus.OPEN, AlertStatus.ACKNOWLEDGED)


def list_alerts(
    db: Session,
    *,
    status: AlertStatus | None = None,
    unresolved_only: bool = False,
    alert_type: AlertType | None = None,
    severity: AlertSeverity | None = None,
    resource_id: int | None = None,
    location_id: int | None = None,
    limit: int = 100,
    offset: int = 0,
) -> tuple[list[AlertRead], int]:
    q = select(Alert)
    if status is not None:
        q = q.where(Alert.status == status)
    if unresolved_only:
        q = q.where(Alert.status.in_(UNRESOLVED))
    if alert_type is not None:
        q = q.where(Alert.alert_type == alert_type)
    if severity is not None:
        q = q.where(Alert.severity == severity)
    if resource_id is not None:
        q = q.where(Alert.resource_id == resource_id)
    if location_id is not None:
        q = q.where(Alert.location_id == location_id)
    total = db.scalar(select(func.count()).select_from(q.with_only_columns(Alert.id).subquery()))
    severity_rank = {"CRITICAL": 0, "HIGH": 1, "MEDIUM": 2, "LOW": 3}
    rows = db.scalars(q.order_by(Alert.created_at.desc(), Alert.id.desc()).limit(limit).offset(offset)).all()
    items = sorted(
        (AlertRead.from_model(a) for a in rows),
        key=lambda a: (a.status == AlertStatus.RESOLVED, severity_rank[a.severity.value]),
    )
    return links.link_alerts(db, items), total or 0


def update_status(db: Session, alert_id: int, data: AlertUpdate) -> AlertRead:
    alert = db.scalars(select(Alert).where(Alert.id == alert_id).with_for_update(of=Alert)).one_or_none()
    if alert is None:
        raise NotFoundError(f"Alert {alert_id} not found")
    check_version(alert, data.version, f"Alert #{alert_id}")
    allowed = {
        AlertStatus.OPEN: {AlertStatus.ACKNOWLEDGED, AlertStatus.RESOLVED},
        AlertStatus.ACKNOWLEDGED: {AlertStatus.OPEN, AlertStatus.RESOLVED},  # back to OPEN = unacknowledge
        AlertStatus.RESOLVED: set(),
    }
    if data.status != alert.status:
        if data.status not in allowed[alert.status]:
            raise ConflictError(f"Cannot change alert status {alert.status.value} -> {data.status.value}")
        alert.status = data.status
        alert.status_changed_by_user_id = acting_user_id()
        if data.status == AlertStatus.RESOLVED:
            alert.resolved_at = utcnow()
    db.commit()
    db.refresh(alert)
    return links.link_alerts(db, [AlertRead.from_model(alert)])[0]


def _upsert(db: Session, fingerprint: str, **fields) -> tuple[Alert, bool]:
    existing = db.scalars(
        select(Alert).where(Alert.fingerprint == fingerprint, Alert.status.in_(UNRESOLVED))
    ).one_or_none()
    if existing is not None:
        # is_simulated follows the latest run that raised the alert: a real ML run confirming an alert first raised
        # by the mock makes it real (and the other way round).
        for key in ("title", "description", "severity", "is_simulated"):
            if key in fields:
                setattr(existing, key, fields[key])
        return existing, False
    alert = Alert(fingerprint=fingerprint, status=AlertStatus.OPEN, **fields)
    db.add(alert)
    db.flush()
    notification_service.on_new_alert(db, alert)  # same transaction as the alert
    return alert, True


def resolve_stale_simulated_ml_alerts(db: Session, resource_id: int, location_id: int, keep: list[Alert]) -> int:
    """After a real ML run for a pair: resolve the mock's ML alerts for it that the real run did not raise again
    (no commit). A simulated alert must not outlive the mock that raised it."""
    keep_ids = {a.id for a in keep}
    stale = [
        a for a in db.scalars(
            select(Alert).where(
                Alert.source == AlertSource.ML, Alert.is_simulated, Alert.status.in_(UNRESOLVED),
                Alert.resource_id == resource_id, Alert.location_id == location_id,
            )
        )
        if a.id not in keep_ids
    ]
    for alert in stale:
        alert.status = AlertStatus.RESOLVED
        alert.resolved_at = utcnow()
    return len(stale)


def add_ml_alerts(db: Session, proposals: list[AlertProposal], *, is_simulated: bool) -> list[Alert]:
    """Store ML-proposed alerts (no commit)."""
    alerts = []
    for p in proposals:
        fingerprint = f"ML:{p.alert_type.value}:{p.resource_id}:{p.location_id}"
        alert, _ = _upsert(
            db,
            fingerprint,
            resource_id=p.resource_id,
            location_id=p.location_id,
            alert_type=p.alert_type,
            severity=p.severity,
            title=p.title,
            description=p.description,
            source=AlertSource.ML,
            is_simulated=is_simulated,
        )
        alerts.append(alert)
    return alerts


def _rule_conditions(db: Session, today: date) -> dict[str, dict]:
    settings = get_settings()
    conditions: dict[str, dict] = {}

    # 1. EXPIRING_SOON: stock in batches expiring within the warning window (or already expired).
    horizon = today + timedelta(days=settings.expiry_warning_days)
    rows = db.scalars(
        select(InventoryBalance)
        .join(Batch, InventoryBalance.batch_id == Batch.id)
        .where(InventoryBalance.quantity > 0, Batch.expiry_date.is_not(None), Batch.expiry_date <= horizon)
    ).all()
    for b in rows:
        days = (b.batch.expiry_date - today).days
        if days < 0:
            severity, when = AlertSeverity.CRITICAL, f"expired on {b.batch.expiry_date}"
        elif days <= 7:
            severity, when = AlertSeverity.HIGH, f"expires in {days} days ({b.batch.expiry_date})"
        else:
            severity, when = AlertSeverity.MEDIUM, f"expires in {days} days ({b.batch.expiry_date})"
        conditions[f"RULE:EXPIRING_SOON:{b.location_id}:{b.batch_id}"] = dict(
            resource_id=b.resource_id,
            location_id=b.location_id,
            alert_type=AlertType.EXPIRING_SOON,
            severity=severity,
            title=f"{b.resource.name} batch {b.batch.batch_number} {when}",
            description=f"{b.quantity} {b.resource.unit} at {b.location.name}.",
        )

    # 2. SUPPLIER_DELAY: deliveries marked DELAYED or past their expected date and still open.
    deliveries = db.scalars(
        select(ExpectedDelivery).where(
            ExpectedDelivery.status.in_(OPEN_DELIVERY_STATUSES),
            or_(ExpectedDelivery.status == DeliveryStatus.DELAYED, ExpectedDelivery.expected_date < today),
        )
    ).all()
    for d in deliveries:
        overdue = (today - d.expected_date).days
        conditions[f"RULE:SUPPLIER_DELAY:{d.id}"] = dict(
            resource_id=d.resource_id,
            location_id=d.destination_location_id,
            alert_type=AlertType.SUPPLIER_DELAY,
            severity=AlertSeverity.HIGH if overdue > 7 else AlertSeverity.MEDIUM,
            title=f"Delivery #{d.id} of {d.resource.name} from {d.supplier.name} is delayed",
            description=(
                f"{d.quantity} {d.resource.unit} expected on {d.expected_date}"
                + (f", {overdue} days overdue" if overdue > 0 else "")
                + f" (status {d.status.value})."
            ),
        )

    # 3. LOW_STOCK: usable stock below the safety stock of the latest non-rejected recommendation.
    latest = (
        select(
            Recommendation.resource_id,
            Recommendation.destination_location_id,
            Recommendation.safety_stock,
            func.row_number()
            .over(
                partition_by=(Recommendation.resource_id, Recommendation.destination_location_id),
                order_by=(Recommendation.created_at.desc(), Recommendation.id.desc()),
            )
            .label("rn"),
        )
        .where(Recommendation.safety_stock.is_not(None), Recommendation.status.not_in((RecommendationStatus.REJECTED, RecommendationStatus.SUPERSEDED)))
        .subquery()
    )
    for resource_id, location_id, safety in db.execute(
        select(latest.c.resource_id, latest.c.destination_location_id, latest.c.safety_stock).where(latest.c.rn == 1)
    ).all():
        available = inventory_service.usable_available_by_location(db, resource_id, today).get(location_id, 0)
        if available < safety:
            resource = db.get(Resource, resource_id)
            location = db.get(Location, location_id)
            conditions[f"RULE:LOW_STOCK:{resource_id}:{location_id}"] = dict(
                resource_id=resource_id,
                location_id=location_id,
                alert_type=AlertType.LOW_STOCK,
                severity=AlertSeverity.CRITICAL if available == 0 else AlertSeverity.HIGH,
                title=f"{resource.name} below safety stock at {location.name}",
                description=f"Usable stock {available} {resource.unit} < safety stock {safety}.",
            )
    return conditions


def evaluate_rules(db: Session, today: date | None = None) -> AlertEvaluationResult:
    today = today or date.today()
    conditions = _rule_conditions(db, today)
    created = 0
    for fingerprint, fields in conditions.items():
        _, is_new = _upsert(db, fingerprint, source=AlertSource.RULE, **fields)
        created += int(is_new)
    resolved = 0
    for alert in db.scalars(
        select(Alert).where(Alert.source == AlertSource.RULE, Alert.status.in_(UNRESOLVED))
    ).all():
        if alert.fingerprint not in conditions:
            alert.status = AlertStatus.RESOLVED
            alert.resolved_at = utcnow()
            resolved += 1
    db.commit()
    open_total = db.scalar(select(func.count(Alert.id)).where(Alert.status.in_(UNRESOLVED))) or 0
    return AlertEvaluationResult(created=created, resolved=resolved, open_total=open_total)
