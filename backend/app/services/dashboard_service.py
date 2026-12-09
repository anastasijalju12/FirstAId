"""Aggregated system overview for the dashboard."""

from datetime import date

from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models import (
    Alert,
    Batch,
    ExpectedDelivery,
    InventoryBalance,
    PurchaseOrder,
    Recommendation,
    Resource,
    SupplierOffer,
)
from app.models.enums import PurchaseRequestStatus
from app.models import PurchaseRequest
from app.models.enums import (
    OPEN_DELIVERY_STATUSES,
    AlertSeverity,
    AlertStatus,
    AlertType,
    PurchaseOrderStatus,
    RecommendationStatus,
    RecommendationType,
    ResourceCategory,
)
from app.schemas.alerts import AlertRead
from app.schemas.dashboard import AttentionCounts, CategoryStock, DashboardSummary, LocationDashboard, ShortageRisk
from app.services import forecast_service, inventory_service, links, procurement_service, recommendation_service
from app.services.lookup import get_location

UNRESOLVED = (AlertStatus.OPEN, AlertStatus.ACKNOWLEDGED)
OPEN_PO = (PurchaseOrderStatus.ORDERED, PurchaseOrderStatus.PARTIALLY_RECEIVED)


def stock_value(db: Session) -> tuple[float | None, int]:
    """Value = quantity x batch unit_cost, falling back to the latest supplier offer price of the resource.
    Returns (value or None if nothing is priced, number of stock lines without any price)."""
    latest_price = (
        select(SupplierOffer.resource_id, SupplierOffer.unit_price)
        .distinct(SupplierOffer.resource_id)
        .order_by(SupplierOffer.resource_id, SupplierOffer.last_updated_at.desc(), SupplierOffer.id.desc())
        .subquery()
    )
    price = func.coalesce(Batch.unit_cost, latest_price.c.unit_price)
    row = db.execute(
        select(
            func.sum(InventoryBalance.quantity * price),
            func.count().filter(price.is_(None)),
        )
        .select_from(InventoryBalance)
        .outerjoin(Batch, InventoryBalance.batch_id == Batch.id)
        .outerjoin(latest_price, latest_price.c.resource_id == InventoryBalance.resource_id)
        .where(InventoryBalance.quantity > 0)
    ).one()
    value, unpriced = row
    return (float(value) if value is not None else None), int(unpriced or 0)


def summary(db: Session) -> DashboardSummary:
    settings = get_settings()
    today = date.today()

    by_category = []
    for cat in ResourceCategory:
        active = db.scalar(
            select(func.count(Resource.id)).where(Resource.category == cat, Resource.is_active.is_(True))
        ) or 0
        qty, avail = db.execute(
            select(
                func.coalesce(func.sum(InventoryBalance.quantity), 0),
                func.coalesce(func.sum(InventoryBalance.quantity - InventoryBalance.reserved_quantity), 0),
            )
            .join(Resource, InventoryBalance.resource_id == Resource.id)
            .where(Resource.category == cat)
        ).one()
        by_category.append(
            CategoryStock(category=cat, active_resources=active, total_quantity=int(qty), total_available=int(avail))
        )

    value, unpriced = stock_value(db)

    sev_rows = db.execute(
        select(Alert.severity, func.count(Alert.id)).where(Alert.status.in_(UNRESOLVED)).group_by(Alert.severity)
    ).all()
    by_severity = {s.value: int(c) for s, c in sev_rows}

    def pending(rt: RecommendationType) -> int:
        return db.scalar(
            select(func.count(Recommendation.id)).where(
                Recommendation.recommendation_type == rt,
                Recommendation.status.in_((RecommendationStatus.PENDING, RecommendationStatus.MODIFIED)),
            )
        ) or 0

    risk_alerts = db.scalars(
        select(Alert)
        .where(
            Alert.status.in_(UNRESOLVED),
            Alert.alert_type.in_((AlertType.PREDICTED_SHORTAGE, AlertType.LOW_STOCK)),
            Alert.resource_id.is_not(None),
        )
        .order_by(Alert.created_at.desc())
        .limit(20)
    ).all()
    risks = []
    for a in risk_alerts:
        available = None
        if a.location_id is not None:
            available = inventory_service.usable_available_by_location(db, a.resource_id, today).get(a.location_id, 0)
        risks.append(
            ShortageRisk(
                resource_id=a.resource_id,
                resource_name=a.resource.name,
                location_id=a.location_id,
                location_name=a.location.name if a.location else None,
                available_quantity=available,
                reason=a.title,
                alert_id=a.id,
            )
        )

    pending_recs, _ = recommendation_service.list_recommendations(db, open_only=True, limit=20)
    movements, _ = inventory_service.list_movements(db, limit=10)

    return DashboardSummary(
        active_resources=sum(c.active_resources for c in by_category),
        by_category=by_category,
        total_stock_quantity=sum(c.total_quantity for c in by_category),
        total_stock_value=round(value, 2) if value is not None else None,
        currency=settings.currency,
        stock_lines_without_price=unpriced,
        open_alerts=sum(by_severity.values()),
        open_alerts_by_severity=by_severity,
        pending_purchase_recommendations=pending(RecommendationType.PURCHASE),
        pending_transfer_recommendations=pending(RecommendationType.TRANSFER),
        open_purchase_orders=db.scalar(
            select(func.count(PurchaseOrder.id)).where(PurchaseOrder.status.in_(OPEN_PO))
        ) or 0,
        open_deliveries=db.scalar(
            select(func.count(ExpectedDelivery.id)).where(ExpectedDelivery.status.in_(OPEN_DELIVERY_STATUSES))
        ) or 0,
        shortage_risks=risks,
        expiring_soon=inventory_service.list_expiring(db, days=settings.expiry_warning_days, limit=10),
        recent_movements=movements,
        attention=attention(db),
        recent_alerts=alerts_needing_attention(db),
        pending_recommendations=pending_recs,
        latest_forecasts=forecast_service.latest_runs(db, limit=6),
    )


SEVERITY_ORDER = case(
    (Alert.severity == AlertSeverity.CRITICAL, 0),
    (Alert.severity == AlertSeverity.HIGH, 1),
    (Alert.severity == AlertSeverity.MEDIUM, 2),
    else_=3,
)


def alerts_needing_attention(db: Session, limit: int = 20, *, location_id: int | None = None) -> list[AlertRead]:
    """Unresolved alerts, OPEN before ACKNOWLEDGED, most severe first, then newest - with suggested actions."""
    q = select(Alert).where(Alert.status.in_((AlertStatus.OPEN, AlertStatus.ACKNOWLEDGED)))
    if location_id is not None:
        q = q.where(Alert.location_id == location_id)
    rows = db.scalars(
        q
        .order_by(case((Alert.status == AlertStatus.OPEN, 0), else_=1), SEVERITY_ORDER,
                  Alert.created_at.desc(), Alert.id.desc())
        .limit(limit)
    ).all()
    return links.link_alerts(db, [AlertRead.from_model(a) for a in rows])


def attention(db: Session, *, location_id: int | None = None) -> AttentionCounts:
    """Admin: everything. With location_id (a local user): alerts of that location only, no recommendations."""
    where = [] if location_id is None else [Alert.location_id == location_id]
    counts = dict(db.execute(select(Alert.status, func.count(Alert.id)).where(*where).group_by(Alert.status)).all())
    urgent = db.scalar(
        select(func.count(Alert.id)).where(
            *where, Alert.status == AlertStatus.OPEN, Alert.severity.in_((AlertSeverity.CRITICAL, AlertSeverity.HIGH))
        )
    ) or 0
    pending = 0 if location_id is not None else db.scalar(
        select(func.count(Recommendation.id)).where(
            Recommendation.status.in_((RecommendationStatus.PENDING, RecommendationStatus.MODIFIED))
        )
    ) or 0
    submitted = 0 if location_id is not None else db.scalar(
        select(func.count(PurchaseRequest.id)).where(PurchaseRequest.status == PurchaseRequestStatus.SUBMITTED)
    ) or 0
    open_alerts = counts.get(AlertStatus.OPEN, 0)
    return AttentionCounts(
        submitted_requests=submitted,
        open_alerts=open_alerts,
        urgent_open_alerts=urgent,
        acknowledged_alerts=counts.get(AlertStatus.ACKNOWLEDGED, 0),
        pending_recommendations=pending,
        total=open_alerts + pending,
    )


def location_dashboard(db: Session, location_id: int) -> LocationDashboard:
    """What a local user sees: their location only, no prices, values, forecasts or recommendations."""
    settings = get_settings()
    location = get_location(db, location_id)
    alerts = [a.model_copy(update={"suggested_actions": []})
              for a in alerts_needing_attention(db, location_id=location_id)]
    deliveries, _ = procurement_service.list_deliveries(db, open_only=True, location_id=location_id, limit=20)
    movements, _ = inventory_service.list_movements(db, location_id=location_id, limit=10)
    expiring = [e.model_copy(update={"unit_cost": None}) for e in
                inventory_service.list_expiring(db, days=settings.expiry_warning_days, location_id=location_id, limit=10)]
    stock = inventory_service.stock_summary(db, location_id=location_id, category=None, resource_id=None, search=None)
    return LocationDashboard(
        location_id=location.id,
        location_name=location.name,
        attention=attention(db, location_id=location_id),
        resources_in_stock=sum(1 for r in stock if r.total_quantity > 0),
        total_stock_quantity=sum(r.total_quantity for r in stock),
        alerts=alerts,
        open_deliveries=deliveries,
        expiring_soon=expiring,
        recent_movements=movements,
    )
