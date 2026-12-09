"""Aggregated system overview for the dashboard."""

from datetime import date

from sqlalchemy import func, select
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
from app.models.enums import (
    OPEN_DELIVERY_STATUSES,
    AlertStatus,
    AlertType,
    PurchaseOrderStatus,
    RecommendationStatus,
    RecommendationType,
    ResourceCategory,
)
from app.schemas.dashboard import CategoryStock, DashboardSummary, ShortageRisk
from app.services import alert_service, forecast_service, inventory_service, recommendation_service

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

    recent_alerts, _ = alert_service.list_alerts(db, unresolved_only=True, limit=10)
    pending_recs, _ = recommendation_service.list_recommendations(db, open_only=True, limit=10)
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
        recent_alerts=recent_alerts,
        pending_recommendations=pending_recs,
        latest_forecasts=forecast_service.latest_runs(db, limit=6),
    )
