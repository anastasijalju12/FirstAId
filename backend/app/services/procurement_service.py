"""Suppliers, offers, purchase orders and expected deliveries.

Expected deliveries are never physical stock. Stock changes only in receive_delivery(), which locks
the delivery row (SELECT ... FOR UPDATE), checks it is still open, and writes the receipt through
inventory_service in the same transaction, so a delivery can be received only once.
"""

from datetime import date, datetime, timedelta
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.context import acting_user_id
from app.core.database import utcnow
from app.core.errors import BusinessValidationError, ConflictError, NotFoundError
from app.models import (
    ExpectedDelivery,
    PurchaseOrder,
    PurchaseOrderItem,
    Recommendation,
    Supplier,
    SupplierOffer,
)
from app.models.enums import (
    OPEN_DELIVERY_STATUSES,
    DeliveryStatus,
    PurchaseOrderStatus,
    RecommendationStatus,
)
from app.schemas.inventory import OperationResult
from app.schemas.procurement import (
    DeliveryCreate,
    DeliveryRead,
    DeliveryReceive,
    DeliveryUpdate,
    PurchaseOrderCreate,
    PurchaseOrderRead,
)
from app.schemas.suppliers import OfferCreate, OfferRead, SupplierCreate
from app.services import inventory_service
from app.services.lookup import get_location, get_resource, get_supplier

DEFAULT_LEAD_TIME_DAYS = 7

# ------------------------------------------------------------------ suppliers


def create_supplier(db: Session, data: SupplierCreate) -> Supplier:
    if data.tax_id and db.scalar(select(Supplier.id).where(Supplier.tax_id == data.tax_id)):
        raise ConflictError(f"A supplier with tax_id {data.tax_id} already exists")
    supplier = Supplier(**data.model_dump())
    db.add(supplier)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise ConflictError("Supplier conflicts with an existing one") from exc
    return supplier


def list_suppliers(
    db: Session, *, is_active: bool | None = True, search: str | None = None
) -> list[Supplier]:
    """Default: active suppliers only (removed ones are hidden). is_active=None lists all."""
    q = select(Supplier).order_by(Supplier.name)
    if is_active is not None:
        q = q.where(Supplier.is_active == is_active)
    if search:
        q = q.where(Supplier.name.ilike(f"%{search.strip()}%"))
    return list(db.scalars(q).all())


def remove_supplier(db: Session, supplier_id: int) -> Supplier:
    """Soft delete (is_active=false): batches, orders, deliveries and offers keep referring to it.
    Refused while the supplier still has open purchase orders or deliveries."""
    supplier = db.scalars(select(Supplier).where(Supplier.id == supplier_id).with_for_update()).one_or_none()
    if supplier is None:
        raise NotFoundError(f"Supplier {supplier_id} not found")
    open_pos = db.scalar(
        select(func.count()).select_from(PurchaseOrder).where(
            PurchaseOrder.supplier_id == supplier_id,
            PurchaseOrder.status.in_([PurchaseOrderStatus.DRAFT, PurchaseOrderStatus.ORDERED,
                                      PurchaseOrderStatus.PARTIALLY_RECEIVED]),
        )
    )
    open_deliveries = db.scalar(
        select(func.count()).select_from(ExpectedDelivery).where(
            ExpectedDelivery.supplier_id == supplier_id, ExpectedDelivery.status.in_(OPEN_DELIVERY_STATUSES)
        )
    )
    if open_pos or open_deliveries:
        raise ConflictError(
            f"Supplier '{supplier.name}' still has {open_pos} open purchase order(s) and {open_deliveries} open "
            "delivery(ies); receive or cancel them first"
        )
    supplier.is_active = False
    db.commit()
    return supplier


def restore_supplier(db: Session, supplier_id: int) -> Supplier:
    supplier = get_supplier(db, supplier_id)
    supplier.is_active = True
    db.commit()
    return supplier


# --------------------------------------------------------------------- offers


def create_offer(db: Session, data: OfferCreate) -> OfferRead:
    get_supplier(db, data.supplier_id, require_active=True)
    get_resource(db, data.resource_id, require_active=True)
    offer = SupplierOffer(**data.model_dump(), last_updated_at=utcnow())
    db.add(offer)
    db.commit()
    return OfferRead.from_model(offer, is_current=True)


def current_offers(db: Session, resource_id: int, *, active_suppliers_only: bool = True) -> list[SupplierOffer]:
    """Current offer per supplier for a resource: the latest one, unless that one was withdrawn."""
    q = (
        select(SupplierOffer)
        .join(Supplier, SupplierOffer.supplier_id == Supplier.id)
        .where(SupplierOffer.resource_id == resource_id)
        .distinct(SupplierOffer.supplier_id)
        .order_by(SupplierOffer.supplier_id, SupplierOffer.last_updated_at.desc(), SupplierOffer.id.desc())
    )
    if active_suppliers_only:
        q = q.where(Supplier.is_active.is_(True))
    return [o for o in db.scalars(q).all() if o.withdrawn_at is None]


def current_offer(db: Session, supplier_id: int, resource_id: int) -> SupplierOffer | None:
    latest = db.scalars(
        select(SupplierOffer)
        .where(SupplierOffer.supplier_id == supplier_id, SupplierOffer.resource_id == resource_id)
        .order_by(SupplierOffer.last_updated_at.desc(), SupplierOffer.id.desc())
        .limit(1)
    ).first()
    return latest if latest is not None and latest.withdrawn_at is None else None


def list_offers(
    db: Session,
    *,
    resource_id: int | None = None,
    supplier_id: int | None = None,
    current_only: bool = True,
    include_removed_suppliers: bool = False,
) -> list[OfferRead]:
    """current_only: only the current offer per (supplier, resource) - withdrawn offers and offers of removed
    suppliers are left out. current_only=false: full history, each row flagged is_current / withdrawn_at."""
    q = select(SupplierOffer).join(Supplier, SupplierOffer.supplier_id == Supplier.id).order_by(
        SupplierOffer.resource_id, SupplierOffer.supplier_id, SupplierOffer.last_updated_at.desc(), SupplierOffer.id.desc()
    )
    if resource_id is not None:
        q = q.where(SupplierOffer.resource_id == resource_id)
    if supplier_id is not None:
        q = q.where(SupplierOffer.supplier_id == supplier_id)
    if not include_removed_suppliers:
        q = q.where(Supplier.is_active.is_(True))
    seen: set[tuple[int, int]] = set()
    result = []
    for o in db.scalars(q).all():
        key = (o.supplier_id, o.resource_id)
        is_current = key not in seen and o.withdrawn_at is None and o.supplier.is_active
        seen.add(key)
        if current_only and not is_current:
            continue
        result.append(OfferRead.from_model(o, is_current=is_current))
    return result


def withdraw_offer(db: Session, offer_id: int) -> OfferRead:
    """Remove an offer: it stops being current (not used for planning or ordering) but stays in history."""
    offer = db.scalars(
        select(SupplierOffer).where(SupplierOffer.id == offer_id).with_for_update(of=SupplierOffer)
    ).one_or_none()
    if offer is None:
        raise NotFoundError(f"Supplier offer {offer_id} not found")
    if offer.withdrawn_at is not None:
        raise ConflictError(f"Offer {offer_id} was already removed")
    offer.withdrawn_at = utcnow()
    db.commit()
    return OfferRead.from_model(offer, is_current=False)


# ----------------------------------------------------------- purchase orders


def _create_purchase_order(
    db: Session,
    *,
    supplier_id: int,
    items: list[dict],
    note: str | None,
    recommendation_id: int | None = None,
    ordered_at: datetime | None = None,
) -> PurchaseOrder:
    """items: dicts with resource_id, destination_location_id, quantity, unit_price, expected_date.
    Creates the PO (status ORDERED), its items and one expected delivery per item. Does not commit."""
    supplier = get_supplier(db, supplier_id, require_active=True)
    ordered_at = ordered_at or utcnow()
    po = PurchaseOrder(
        supplier_id=supplier.id, status=PurchaseOrderStatus.ORDERED, recommendation_id=recommendation_id, note=note
    )
    po.created_at = ordered_at
    db.add(po)
    db.flush()
    for it in items:
        get_resource(db, it["resource_id"], require_active=True)
        location = get_location(db, it["destination_location_id"])
        offer = current_offer(db, supplier.id, it["resource_id"])
        unit_price = it.get("unit_price")
        if unit_price is None and offer is not None:
            unit_price = offer.unit_price
        expected_date = it.get("expected_date")
        if expected_date is None:
            lead = offer.lead_time_days if offer else DEFAULT_LEAD_TIME_DAYS
            expected_date = ordered_at.date() + timedelta(days=lead)
        if expected_date < ordered_at.date():
            raise BusinessValidationError("expected_date cannot be before the order date")
        item = PurchaseOrderItem(
            purchase_order_id=po.id,
            resource_id=it["resource_id"],
            destination_location_id=location.id,
            quantity=it["quantity"],
            unit_price=Decimal(unit_price) if unit_price is not None else None,
        )
        db.add(item)
        db.flush()
        db.add(
            ExpectedDelivery(
                supplier_id=supplier.id,
                resource_id=it["resource_id"],
                destination_location_id=location.id,
                purchase_order_item_id=item.id,
                quantity=it["quantity"],
                ordered_at=ordered_at,
                expected_date=expected_date,
                status=DeliveryStatus.PENDING,
            )
        )
    db.flush()
    db.refresh(po)
    return po


def create_purchase_order(db: Session, data: PurchaseOrderCreate) -> PurchaseOrderRead:
    po = _create_purchase_order(
        db, supplier_id=data.supplier_id, items=[i.model_dump() for i in data.items], note=data.note
    )
    db.commit()
    return get_purchase_order(db, po.id)


def get_purchase_order(db: Session, po_id: int) -> PurchaseOrderRead:
    po = db.scalars(
        select(PurchaseOrder).where(PurchaseOrder.id == po_id).execution_options(populate_existing=True)
    ).one_or_none()
    if po is None:
        raise NotFoundError(f"Purchase order {po_id} not found")
    return PurchaseOrderRead.from_model(po)


def list_purchase_orders(
    db: Session, *, status: PurchaseOrderStatus | None = None, supplier_id: int | None = None, limit: int = 100,
    offset: int = 0,
) -> tuple[list[PurchaseOrderRead], int]:
    q = select(PurchaseOrder)
    if status is not None:
        q = q.where(PurchaseOrder.status == status)
    if supplier_id is not None:
        q = q.where(PurchaseOrder.supplier_id == supplier_id)
    total = db.scalar(select(func.count()).select_from(q.with_only_columns(PurchaseOrder.id).subquery()))
    rows = db.scalars(q.order_by(PurchaseOrder.created_at.desc(), PurchaseOrder.id.desc()).limit(limit).offset(offset))
    return [PurchaseOrderRead.from_model(po) for po in rows.unique().all()], total or 0


def _refresh_po_status(db: Session, po_id: int) -> None:
    """Derive PO status from its deliveries; complete the linked recommendation when fully received."""
    po = db.scalars(
        select(PurchaseOrder).where(PurchaseOrder.id == po_id).with_for_update(of=PurchaseOrder)
        .execution_options(populate_existing=True)
    ).one()
    statuses = [
        d.status
        for d in db.scalars(
            select(ExpectedDelivery)
            .join(PurchaseOrderItem, ExpectedDelivery.purchase_order_item_id == PurchaseOrderItem.id)
            .where(PurchaseOrderItem.purchase_order_id == po_id)
            .execution_options(populate_existing=True)
        ).all()
    ]
    if not statuses:
        return
    received = sum(s == DeliveryStatus.RECEIVED for s in statuses)
    cancelled = sum(s == DeliveryStatus.CANCELLED for s in statuses)
    open_ = len(statuses) - received - cancelled
    if open_ == 0 and received == 0:
        po.status = PurchaseOrderStatus.CANCELLED
    elif open_ == 0:
        po.status = PurchaseOrderStatus.RECEIVED
    elif received > 0:
        po.status = PurchaseOrderStatus.PARTIALLY_RECEIVED
    else:
        po.status = PurchaseOrderStatus.ORDERED
    po.updated_at = utcnow()
    if po.recommendation_id is not None and po.status == PurchaseOrderStatus.RECEIVED:
        rec = db.get(Recommendation, po.recommendation_id)
        if rec is not None and rec.status == RecommendationStatus.ACCEPTED:
            rec.status = RecommendationStatus.COMPLETED


# ----------------------------------------------------------------- deliveries


def _get_delivery(db: Session, delivery_id: int, *, lock: bool = False) -> ExpectedDelivery:
    q = select(ExpectedDelivery).where(ExpectedDelivery.id == delivery_id).execution_options(populate_existing=True)
    if lock:
        q = q.with_for_update(of=ExpectedDelivery)
    delivery = db.scalars(q).one_or_none()
    if delivery is None:
        raise NotFoundError(f"Delivery {delivery_id} not found")
    return delivery


def create_delivery(db: Session, data: DeliveryCreate) -> DeliveryRead:
    get_supplier(db, data.supplier_id, require_active=True)
    get_resource(db, data.resource_id, require_active=True)
    get_location(db, data.destination_location_id)
    if data.status not in (DeliveryStatus.PENDING, DeliveryStatus.IN_TRANSIT):
        raise BusinessValidationError("A new delivery must be PENDING or IN_TRANSIT")
    delivery = ExpectedDelivery(
        supplier_id=data.supplier_id,
        resource_id=data.resource_id,
        destination_location_id=data.destination_location_id,
        quantity=data.quantity,
        ordered_at=data.ordered_at or utcnow(),
        expected_date=data.expected_date,
        status=data.status,
        note=data.note,
    )
    db.add(delivery)
    db.commit()
    return DeliveryRead.from_model(_get_delivery(db, delivery.id))


def get_delivery(db: Session, delivery_id: int) -> DeliveryRead:
    return DeliveryRead.from_model(_get_delivery(db, delivery_id))


def list_deliveries(
    db: Session,
    *,
    status: DeliveryStatus | None = None,
    open_only: bool = False,
    supplier_id: int | None = None,
    resource_id: int | None = None,
    location_id: int | None = None,
    limit: int = 100,
    offset: int = 0,
) -> tuple[list[DeliveryRead], int]:
    q = select(ExpectedDelivery)
    if status is not None:
        q = q.where(ExpectedDelivery.status == status)
    if open_only:
        q = q.where(ExpectedDelivery.status.in_(OPEN_DELIVERY_STATUSES))
    if supplier_id is not None:
        q = q.where(ExpectedDelivery.supplier_id == supplier_id)
    if resource_id is not None:
        q = q.where(ExpectedDelivery.resource_id == resource_id)
    if location_id is not None:
        q = q.where(ExpectedDelivery.destination_location_id == location_id)
    total = db.scalar(select(func.count()).select_from(q.with_only_columns(ExpectedDelivery.id).subquery()))
    rows = db.scalars(
        q.order_by(ExpectedDelivery.expected_date.desc(), ExpectedDelivery.id.desc()).limit(limit).offset(offset)
    ).all()
    today = date.today()
    return [DeliveryRead.from_model(d, today) for d in rows], total or 0


_ALLOWED_STATUS_CHANGES = {
    DeliveryStatus.PENDING: {DeliveryStatus.IN_TRANSIT, DeliveryStatus.DELAYED, DeliveryStatus.CANCELLED},
    DeliveryStatus.IN_TRANSIT: {DeliveryStatus.DELAYED, DeliveryStatus.CANCELLED, DeliveryStatus.PENDING},
    DeliveryStatus.DELAYED: {DeliveryStatus.IN_TRANSIT, DeliveryStatus.CANCELLED, DeliveryStatus.PENDING},
    DeliveryStatus.RECEIVED: set(),
    DeliveryStatus.CANCELLED: set(),
}


def update_delivery(db: Session, delivery_id: int, data: DeliveryUpdate) -> DeliveryRead:
    delivery = _get_delivery(db, delivery_id, lock=True)
    if delivery.status in (DeliveryStatus.RECEIVED, DeliveryStatus.CANCELLED):
        raise ConflictError(f"Delivery {delivery_id} is {delivery.status.value} and can no longer be changed")
    if data.status is not None and data.status != delivery.status:
        if data.status == DeliveryStatus.RECEIVED:
            raise BusinessValidationError("Use POST /deliveries/{id}/receive to record a physical receipt")
        if data.status not in _ALLOWED_STATUS_CHANGES[delivery.status]:
            raise ConflictError(f"Cannot change delivery status {delivery.status.value} -> {data.status.value}")
        delivery.status = data.status
    if data.expected_date is not None:
        delivery.expected_date = data.expected_date
    if data.note is not None:
        delivery.note = data.note
    db.flush()
    if delivery.purchase_order_item_id is not None:
        _refresh_po_status(db, delivery.purchase_order_item.purchase_order_id)
    db.commit()
    return get_delivery(db, delivery_id)


def receive_delivery(
    db: Session, delivery_id: int, data: DeliveryReceive, *, occurred_at: datetime | None = None
) -> tuple[DeliveryRead, OperationResult]:
    delivery = _get_delivery(db, delivery_id, lock=True)  # row lock: concurrent receipts wait here
    if delivery.status == DeliveryStatus.RECEIVED:
        raise ConflictError(f"Delivery {delivery_id} was already received at {delivery.actual_received_at}")
    if delivery.status == DeliveryStatus.CANCELLED:
        raise ConflictError(f"Delivery {delivery_id} is cancelled")

    unit_cost = data.unit_cost
    if unit_cost is None and delivery.purchase_order_item is not None:
        unit_cost = delivery.purchase_order_item.unit_price
    quantity = data.received_quantity or delivery.quantity

    op = inventory_service._Operation(occurred_at=occurred_at)
    inventory_service._receive(
        db,
        op,
        resource_id=delivery.resource_id,
        location_id=delivery.destination_location_id,
        quantity=quantity,
        batch_number=data.batch_number,
        expiry_date=data.expiry_date,
        supplier_id=delivery.supplier_id,
        unit_cost=unit_cost,
        note=data.note or f"Receipt of delivery #{delivery.id}",
        reference_type="DELIVERY",
        reference_id=delivery.id,
    )
    delivery.status = DeliveryStatus.RECEIVED
    delivery.received_quantity = quantity
    delivery.actual_received_at = occurred_at or utcnow()
    delivery.received_by_user_id = acting_user_id()
    db.flush()
    if delivery.purchase_order_item_id is not None:
        _refresh_po_status(db, delivery.purchase_order_item.purchase_order_id)
    inventory_service._commit(db)
    return get_delivery(db, delivery_id), op.result()


def open_deliveries_for(db: Session, resource_id: int, location_id: int | None = None) -> list[ExpectedDelivery]:
    q = select(ExpectedDelivery).where(
        ExpectedDelivery.resource_id == resource_id, ExpectedDelivery.status.in_(OPEN_DELIVERY_STATUSES)
    )
    if location_id is not None:
        q = q.where(ExpectedDelivery.destination_location_id == location_id)
    return list(db.scalars(q.order_by(ExpectedDelivery.expected_date)).all())
