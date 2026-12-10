"""Inventory business logic: the ONLY code that changes inventory_balances.

Every change follows the same pattern, inside one SQL transaction:
  1. lock the affected inventory_balances rows (SELECT ... FOR UPDATE),
  2. check the rule (no negative stock, quantity >= reserved),
  3. update the balance and insert the matching stock_movements row (signed quantity).
Any exception rolls the whole transaction back, so a balance never changes without its movement.

Functions prefixed with `_` do not commit (they are composed by other services, e.g. delivery
receipt); public functions commit and return an OperationResult.
"""

import uuid
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

from sqlalchemy import and_, case, func, or_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.database import utcnow
from app.core.errors import BusinessValidationError, ConflictError, InsufficientStockError
from app.models import (
    Batch,
    ConsumptionRecord,
    InventoryBalance,
    Location,
    Recommendation,
    Resource,
    StockMovement,
)
from app.models.enums import (
    ConsumptionSource,
    MovementType,
    RecommendationStatus,
    RecommendationType,
    ResourceCategory,
    requires_batches,
)
from app.schemas.inventory import (
    AdjustmentCreate,
    BalanceRead,
    ConsumptionCreate,
    ExpiredWriteOffItem,
    ExpiredWriteOffResult,
    ExpiringItem,
    LocationTotal,
    MovementRead,
    OperationResult,
    ReceiptCreate,
    ResourceStock,
    ResourceSummary,
    TransferCreate,
)
from app.services.lookup import get_batch_of_resource, get_location, get_resource, get_supplier


@dataclass
class _Operation:
    """Collects what one business operation wrote."""

    operation_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    occurred_at: datetime | None = None
    movements: list[StockMovement] = field(default_factory=list)
    balances: dict[int, InventoryBalance] = field(default_factory=dict)

    def result(self) -> OperationResult:
        return OperationResult(
            operation_id=self.operation_id,
            movements=[MovementRead.from_model(m) for m in self.movements],
            balances=[BalanceRead.from_model(b) for b in self.balances.values()],
        )


# ------------------------------------------------------------------ low level


def _lock_balance(db: Session, location_id: int, resource_id: int, batch_id: int | None, *, create: bool):
    """Return the balance row locked FOR UPDATE; create it (quantity 0) first if `create`."""
    if create:
        db.execute(
            pg_insert(InventoryBalance)
            .values(
                location_id=location_id,
                resource_id=resource_id,
                batch_id=batch_id,
                quantity=0,
                reserved_quantity=0,
                updated_at=utcnow(),
            )
            .on_conflict_do_nothing(index_elements=["location_id", "resource_id", "batch_id"])
        )
    batch_cond = InventoryBalance.batch_id.is_(None) if batch_id is None else InventoryBalance.batch_id == batch_id
    return db.scalars(
        select(InventoryBalance)
        .where(
            InventoryBalance.location_id == location_id,
            InventoryBalance.resource_id == resource_id,
            batch_cond,
        )
        .with_for_update(of=InventoryBalance)
        .execution_options(populate_existing=True)
    ).one_or_none()


def _apply(
    db: Session,
    op: _Operation,
    balance: InventoryBalance,
    delta: int,
    movement_type: MovementType,
    *,
    note: str | None = None,
    reference_type: str | None = None,
    reference_id: int | None = None,
    document_number: str | None = None,
) -> StockMovement:
    """Change a LOCKED balance by `delta` and write the movement. Never lets stock go negative."""
    new_quantity = balance.quantity + delta
    if new_quantity < balance.reserved_quantity or new_quantity < 0:
        available = balance.quantity - balance.reserved_quantity
        raise InsufficientStockError(
            f"Insufficient stock: requested {-delta}, available {available} "
            f"(location {balance.location_id}, resource {balance.resource_id}, batch {balance.batch_id})",
            available=available,
        )
    balance.quantity = new_quantity
    balance.updated_at = op.occurred_at or utcnow()
    movement = StockMovement(
        resource_id=balance.resource_id,
        batch_id=balance.batch_id,
        location_id=balance.location_id,
        movement_type=movement_type,
        quantity=delta,
        reference_type=reference_type,
        reference_id=reference_id,
        operation_id=op.operation_id,
        document_number=document_number,
        note=note,
    )
    if op.occurred_at is not None:
        movement.created_at = op.occurred_at
    db.add(movement)
    db.flush()
    op.movements.append(movement)
    op.balances[balance.id] = balance
    return movement


def _allocate(
    db: Session,
    location_id: int,
    resource_id: int,
    quantity: int,
    as_of: date,
    batch_id: int | None = None,
) -> list[tuple[InventoryBalance, int]]:
    """Lock and pick the balances to take `quantity` from.

    With batch_id: that batch only. Without: FEFO (earliest expiry first, rows without expiry last),
    skipping expired batches; one request may be split across several batches.
    """
    if batch_id is not None:
        batch = db.get(Batch, batch_id)
        if batch is not None and batch.expiry_date is not None and batch.expiry_date < as_of:
            raise ConflictError(f"Batch {batch.batch_number} expired on {batch.expiry_date}")
        balance = _lock_balance(db, location_id, resource_id, batch_id, create=False)
        available = balance.available_quantity if balance else 0
        if available < quantity:
            raise InsufficientStockError(
                f"Insufficient stock in batch {batch_id}: requested {quantity}, available {available}",
                available=available,
            )
        return [(balance, quantity)]

    rows = db.scalars(
        select(InventoryBalance)
        .outerjoin(Batch, InventoryBalance.batch_id == Batch.id)
        .where(
            InventoryBalance.location_id == location_id,
            InventoryBalance.resource_id == resource_id,
            InventoryBalance.quantity > InventoryBalance.reserved_quantity,
            or_(Batch.id.is_(None), Batch.expiry_date.is_(None), Batch.expiry_date >= as_of),
        )
        .order_by(Batch.expiry_date.asc().nulls_last(), InventoryBalance.id)
        .with_for_update(of=InventoryBalance)
        .execution_options(populate_existing=True)
    ).all()
    total = sum(b.available_quantity for b in rows)
    if total < quantity:
        raise InsufficientStockError(
            f"Insufficient stock at location {location_id}: requested {quantity}, available {total}"
            " (expired batches excluded)",
            available=total,
        )
    plan: list[tuple[InventoryBalance, int]] = []
    remaining = quantity
    for b in rows:
        take = min(b.available_quantity, remaining)
        plan.append((b, take))
        remaining -= take
        if remaining == 0:
            break
    return plan


def _commit(db: Session) -> None:
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise ConflictError(f"Conflicting concurrent change: {exc.orig}") from exc


def _check_batch_fields(resource: Resource, batch_number: str | None, expiry_date: date | None) -> None:
    if requires_batches(resource.category):
        if not batch_number or expiry_date is None:
            raise BusinessValidationError(
                f"{resource.category.value} '{resource.name}' is batch-tracked: batch_number and expiry_date are required"
            )
    elif batch_number is not None or expiry_date is not None:
        raise BusinessValidationError(
            f"{resource.category.value} '{resource.name}' is not batch-tracked: omit batch_number and expiry_date"
        )


def _get_or_create_batch(
    db: Session, resource: Resource, batch_number: str, expiry_date: date, supplier_id: int | None,
    unit_cost, received_at: datetime | None,
) -> Batch:
    db.execute(
        pg_insert(Batch)
        .values(
            resource_id=resource.id,
            batch_number=batch_number,
            expiry_date=expiry_date,
            supplier_id=supplier_id,
            unit_cost=unit_cost,
            received_at=received_at or utcnow(),
        )
        .on_conflict_do_nothing(index_elements=["resource_id", "batch_number"])
    )
    batch = db.scalars(
        select(Batch)
        .where(Batch.resource_id == resource.id, Batch.batch_number == batch_number)
        .execution_options(populate_existing=True)
    ).one()
    if batch.expiry_date != expiry_date:
        raise ConflictError(
            f"Batch {batch_number} of '{resource.name}' already exists with expiry date {batch.expiry_date}"
        )
    if batch.unit_cost is None and unit_cost is not None:
        batch.unit_cost = unit_cost
    return batch


# ------------------------------------------------------------------ operations


def _receive(
    db: Session,
    op: _Operation,
    *,
    resource_id: int,
    location_id: int,
    quantity: int,
    batch_number: str | None,
    expiry_date: date | None,
    supplier_id: int | None,
    unit_cost=None,
    document_number: str | None = None,
    note: str | None = None,
    reference_type: str | None = None,
    reference_id: int | None = None,
) -> StockMovement:
    resource = get_resource(db, resource_id, require_active=True)
    get_location(db, location_id)
    if supplier_id is not None:
        get_supplier(db, supplier_id)
    if quantity <= 0:
        raise BusinessValidationError("quantity must be positive")
    _check_batch_fields(resource, batch_number, expiry_date)
    if document_number is not None:
        exists = db.scalar(select(StockMovement.id).where(StockMovement.document_number == document_number))
        if exists:
            raise ConflictError(f"A receipt with document number '{document_number}' was already recorded")

    batch_id = None
    if batch_number is not None:
        batch = _get_or_create_batch(
            db, resource, batch_number, expiry_date, supplier_id, unit_cost, op.occurred_at
        )
        batch_id = batch.id
    balance = _lock_balance(db, location_id, resource_id, batch_id, create=True)
    return _apply(
        db, op, balance, quantity, MovementType.RECEIPT,
        note=note, reference_type=reference_type, reference_id=reference_id, document_number=document_number,
    )


def receive(db: Session, data: ReceiptCreate, *, occurred_at: datetime | None = None) -> OperationResult:
    op = _Operation(occurred_at=occurred_at)
    _receive(
        db, op,
        resource_id=data.resource_id,
        location_id=data.location_id,
        quantity=data.quantity,
        batch_number=data.batch_number,
        expiry_date=data.expiry_date,
        supplier_id=data.supplier_id,
        unit_cost=data.unit_cost,
        document_number=data.document_number,
        note=data.note,
        reference_type="DIRECT_RECEIPT",
    )
    _commit(db)
    return op.result()


def consume(
    db: Session,
    data: ConsumptionCreate,
    *,
    occurred_at: datetime | None = None,
    source: ConsumptionSource = ConsumptionSource.INVENTORY_MOVEMENT,
    commit: bool = True,
) -> OperationResult:
    get_resource(db, data.resource_id)
    get_location(db, data.location_id)
    today = date.today()
    consumption_date = data.consumption_date or (occurred_at.date() if occurred_at else today)
    if consumption_date > today:
        raise BusinessValidationError("consumption_date cannot be in the future")
    if data.batch_id is not None:
        get_batch_of_resource(db, data.batch_id, data.resource_id)

    op = _Operation(occurred_at=occurred_at)
    plan = _allocate(db, data.location_id, data.resource_id, data.quantity, consumption_date, data.batch_id)
    for balance, qty in plan:
        movement = _apply(db, op, balance, -qty, MovementType.CONSUMPTION, note=data.note)
        record = ConsumptionRecord(
            resource_id=data.resource_id,
            location_id=data.location_id,
            date=consumption_date,
            quantity=qty,
            source=source,
            stock_movement_id=movement.id,
        )
        if occurred_at is not None:
            record.created_at = occurred_at
        db.add(record)
    db.flush()
    if commit:
        _commit(db)
    return op.result()


def transfer(db: Session, data: TransferCreate, *, occurred_at: datetime | None = None) -> OperationResult:
    get_resource(db, data.resource_id)
    source = get_location(db, data.from_location_id)
    destination = get_location(db, data.to_location_id)
    if source.organization_id != destination.organization_id:
        raise BusinessValidationError("Transfers are only possible between locations of the same organization")
    if data.batch_id is not None:
        get_batch_of_resource(db, data.batch_id, data.resource_id)

    recommendation = None
    if data.recommendation_id is not None:
        recommendation = db.scalars(
            select(Recommendation)
            .where(Recommendation.id == data.recommendation_id)
            .with_for_update(of=Recommendation)
            .execution_options(populate_existing=True)
        ).one_or_none()
        if recommendation is None:
            raise BusinessValidationError(f"Recommendation {data.recommendation_id} not found")
        if recommendation.recommendation_type != RecommendationType.TRANSFER:
            raise BusinessValidationError("Only a TRANSFER recommendation can be executed by a transfer")
        if recommendation.status != RecommendationStatus.ACCEPTED:
            raise ConflictError(
                f"Recommendation {recommendation.id} is {recommendation.status.value}; it must be ACCEPTED"
            )
        if (
            recommendation.resource_id != data.resource_id
            or recommendation.source_location_id != data.from_location_id
            or recommendation.destination_location_id != data.to_location_id
        ):
            raise BusinessValidationError("Transfer resource/locations do not match the recommendation")

    op = _Operation(occurred_at=occurred_at)
    ref_type, ref_id = ("RECOMMENDATION", recommendation.id) if recommendation else (None, None)
    as_of = occurred_at.date() if occurred_at else date.today()
    plan = _allocate(db, data.from_location_id, data.resource_id, data.quantity, as_of, data.batch_id)
    for balance, qty in plan:
        _apply(db, op, balance, -qty, MovementType.TRANSFER_OUT, note=data.note,
               reference_type=ref_type, reference_id=ref_id)
        dest_balance = _lock_balance(db, data.to_location_id, data.resource_id, balance.batch_id, create=True)
        _apply(db, op, dest_balance, qty, MovementType.TRANSFER_IN, note=data.note,
               reference_type=ref_type, reference_id=ref_id)
    if recommendation is not None:
        recommendation.status = RecommendationStatus.COMPLETED
    _commit(db)
    return op.result()


def adjust(db: Session, data: AdjustmentCreate, *, occurred_at: datetime | None = None) -> OperationResult:
    resource = get_resource(db, data.resource_id)
    get_location(db, data.location_id)
    if requires_batches(resource.category) and data.batch_id is None:
        raise BusinessValidationError(f"'{resource.name}' is batch-tracked: batch_id is required for adjustments")
    if not requires_batches(resource.category) and data.batch_id is not None:
        raise BusinessValidationError(f"'{resource.name}' is not batch-tracked: omit batch_id")
    if data.batch_id is not None:
        get_batch_of_resource(db, data.batch_id, data.resource_id)

    op = _Operation(occurred_at=occurred_at)
    balance = _lock_balance(db, data.location_id, data.resource_id, data.batch_id, create=data.quantity_change > 0)
    if balance is None:
        raise InsufficientStockError("No stock recorded for this resource/batch at this location", available=0)
    _apply(db, op, balance, data.quantity_change, MovementType.ADJUSTMENT, note=data.note)
    _commit(db)
    return op.result()


def write_off_expired(
    db: Session, *, location_id: int | None = None, resource_id: int | None = None,
    batch_ids: list[int] | None = None, dry_run: bool = False, today: date | None = None,
    occurred_at: datetime | None = None,
) -> ExpiredWriteOffResult:
    """Sets the unreserved stock of every expired batch (expiry date before today: the expiry date is the last usable
    day) to 0, with ADJUSTMENT movements noted "Expired write-off", in one transaction with the balances locked.
    Never a consumption: expired stock is not demand and must not enter the forecast history. Reserved quantity is
    left alone and reported. dry_run: only lists what would be written off. A second call finds nothing."""
    today = today or date.today()
    q = (
        select(InventoryBalance)
        .join(Batch, InventoryBalance.batch_id == Batch.id)
        .where(InventoryBalance.quantity > 0, Batch.expiry_date.is_not(None), Batch.expiry_date < today)
        .order_by(InventoryBalance.id)
    )
    if location_id is not None:
        q = q.where(InventoryBalance.location_id == location_id)
    if resource_id is not None:
        q = q.where(InventoryBalance.resource_id == resource_id)
    if batch_ids is not None:
        q = q.where(InventoryBalance.batch_id.in_(batch_ids))
    if not dry_run:
        q = q.with_for_update(of=InventoryBalance)
    op = _Operation(occurred_at=occurred_at)
    items: list[ExpiredWriteOffItem] = []
    for b in db.scalars(q).all():
        amount = b.quantity - b.reserved_quantity
        if amount > 0 and not dry_run:
            _apply(db, op, b, -amount, MovementType.ADJUSTMENT,
                   note=f"Expired write-off (batch {b.batch.batch_number} expired on {b.batch.expiry_date})")
        items.append(ExpiredWriteOffItem(
            resource_id=b.resource_id, resource_name=b.resource.name, unit=b.resource.unit,
            location_id=b.location_id, location_name=b.location.name, batch_id=b.batch_id,
            batch_number=b.batch.batch_number, expiry_date=b.batch.expiry_date,
            quantity=max(amount, 0), reserved_kept=b.reserved_quantity,
        ))
    if op.movements:
        _commit(db)
    else:
        db.rollback()  # release the locks
    return ExpiredWriteOffResult(
        dry_run=dry_run, operation_id=op.operation_id if op.movements else None, items=items,
        total_quantity=sum(i.quantity for i in items), reserved_kept_total=sum(i.reserved_kept for i in items),
    )


# ------------------------------------------------------------------ queries


def _balance_query(
    *,
    location_id: int | None = None,
    category: ResourceCategory | None = None,
    resource_id: int | None = None,
    search: str | None = None,
    expiring_before: date | None = None,
    include_zero: bool = False,
):
    q = select(InventoryBalance).join(Resource, InventoryBalance.resource_id == Resource.id).outerjoin(
        Batch, InventoryBalance.batch_id == Batch.id
    )
    if location_id is not None:
        q = q.where(InventoryBalance.location_id == location_id)
    if category is not None:
        q = q.where(Resource.category == category)
    if resource_id is not None:
        q = q.where(InventoryBalance.resource_id == resource_id)
    if search:
        like = f"%{search.strip()}%"
        q = q.where(or_(Resource.name.ilike(like), Resource.code.ilike(like), Batch.batch_number.ilike(like)))
    if expiring_before is not None:
        q = q.where(Batch.expiry_date.is_not(None), Batch.expiry_date <= expiring_before)
    if not include_zero:
        q = q.where(InventoryBalance.quantity > 0)
    return q


def _fefo_next_balance_ids(db: Session, rows: list[InventoryBalance], today: date) -> set[int]:
    """Balance ids of the batch that FEFO consumption would take first, per (location, resource),
    for pairs that hold at least two usable batches. Same ordering as `_allocate`."""
    pairs = {(b.location_id, b.resource_id) for b in rows if b.batch_id is not None}
    if not pairs:
        return set()
    candidates = db.execute(
        select(InventoryBalance.id, InventoryBalance.location_id, InventoryBalance.resource_id)
        .join(Batch, InventoryBalance.batch_id == Batch.id)
        .where(
            InventoryBalance.resource_id.in_({r for _, r in pairs}),
            InventoryBalance.location_id.in_({loc for loc, _ in pairs}),
            InventoryBalance.quantity > InventoryBalance.reserved_quantity,
            or_(Batch.expiry_date.is_(None), Batch.expiry_date >= today),
        )
        .order_by(Batch.expiry_date.asc().nulls_last(), InventoryBalance.id)
    ).all()
    first: dict[tuple[int, int], int] = {}
    counts: dict[tuple[int, int], int] = {}
    for balance_id, loc, res in candidates:
        key = (loc, res)
        first.setdefault(key, balance_id)
        counts[key] = counts.get(key, 0) + 1
    return {bid for key, bid in first.items() if counts[key] >= 2 and key in pairs}


def _with_fefo_flags(db: Session, rows: list[InventoryBalance], today: date) -> list[BalanceRead]:
    use_first = _fefo_next_balance_ids(db, rows, today)
    return [BalanceRead.from_model(b, today).model_copy(update={"use_first": b.id in use_first}) for b in rows]


def list_balances(db: Session, *, limit: int = 100, offset: int = 0, **filters) -> tuple[list[BalanceRead], int]:
    q = _balance_query(**filters)
    total = db.scalar(select(func.count()).select_from(q.with_only_columns(InventoryBalance.id).subquery()))
    rows = db.scalars(
        q.order_by(Resource.name, InventoryBalance.location_id, Batch.expiry_date.asc().nulls_last())
        .limit(limit)
        .offset(offset)
    ).all()
    return _with_fefo_flags(db, list(rows), date.today()), total or 0


def resource_stock(db: Session, resource_id: int, location_id: int | None = None) -> ResourceStock:
    resource = get_resource(db, resource_id)
    q = _balance_query(resource_id=resource_id, location_id=location_id)
    rows = db.scalars(q.order_by(InventoryBalance.location_id, Batch.expiry_date.asc().nulls_last())).all()
    balances = _with_fefo_flags(db, list(rows), date.today())
    return ResourceStock(
        resource_id=resource.id,
        resource_name=resource.name,
        category=resource.category,
        unit=resource.unit,
        total_quantity=sum(b.quantity for b in balances),
        total_reserved=sum(b.reserved_quantity for b in balances),
        total_available=sum(b.available_quantity for b in balances),
        balances=balances,
    )


def stock_summary(
    db: Session,
    *,
    location_id: int | None = None,
    category: ResourceCategory | None = None,
    resource_id: int | None = None,
    search: str | None = None,
    include_inactive: bool = False,
    today: date | None = None,
) -> list[ResourceSummary]:
    """Per-resource totals computed in SQL. Resources without stock are listed with zeros."""
    today = today or date.today()
    expired = and_(Batch.expiry_date.is_not(None), Batch.expiry_date < today)
    join_cond = and_(InventoryBalance.resource_id == Resource.id, InventoryBalance.quantity > 0)
    if location_id is not None:
        join_cond = and_(join_cond, InventoryBalance.location_id == location_id)
    qty = func.coalesce(func.sum(InventoryBalance.quantity), 0)
    reserved = func.coalesce(func.sum(InventoryBalance.reserved_quantity), 0)
    expired_qty = func.coalesce(func.sum(case((expired, InventoryBalance.quantity), else_=0)), 0)
    expired_avail = func.coalesce(
        func.sum(case((expired, InventoryBalance.quantity - InventoryBalance.reserved_quantity), else_=0)), 0
    )
    nearest = func.min(case((expired, None), else_=Batch.expiry_date))
    batch_count = func.count(func.distinct(InventoryBalance.batch_id))

    filters = []
    if not include_inactive:
        filters.append(Resource.is_active.is_(True))
    if category is not None:
        filters.append(Resource.category == category)
    if resource_id is not None:
        filters.append(Resource.id == resource_id)
    if search:
        like = f"%{search.strip()}%"
        filters.append(or_(Resource.name.ilike(like), Resource.code.ilike(like)))

    totals = db.execute(
        select(
            Resource.id, Resource.name, Resource.code, Resource.category, Resource.unit, Resource.is_active,
            qty, reserved, expired_qty, expired_avail, func.count(func.distinct(InventoryBalance.location_id)),
            batch_count, nearest,
        )
        .select_from(Resource)
        .outerjoin(InventoryBalance, join_cond)
        .outerjoin(Batch, InventoryBalance.batch_id == Batch.id)
        .where(*filters)
        .group_by(Resource.id)
        .order_by(Resource.name)
    ).all()

    per_location: dict[int, list[LocationTotal]] = {}
    loc_rows = db.execute(
        select(
            InventoryBalance.resource_id, Location.id, Location.name, qty, reserved, expired_qty, batch_count, nearest,
        )
        .select_from(InventoryBalance)
        .join(Resource, InventoryBalance.resource_id == Resource.id)
        .join(Location, InventoryBalance.location_id == Location.id)
        .outerjoin(Batch, InventoryBalance.batch_id == Batch.id)
        .where(join_cond, *filters)
        .group_by(InventoryBalance.resource_id, Location.id, Location.name)
        .order_by(Location.name)
    ).all()
    for rid, lid, lname, q, r, e, bc, ne in loc_rows:
        per_location.setdefault(rid, []).append(LocationTotal(
            location_id=lid, location_name=lname, quantity=int(q), reserved_quantity=int(r),
            available_quantity=int(q) - int(r), expired_quantity=int(e), batch_count=int(bc), nearest_expiry=ne,
        ))

    result = []
    for rid, name, code, cat, unit, active, q, r, e, ea, lc, bc, ne in totals:
        result.append(ResourceSummary(
            resource_id=rid, resource_name=name, resource_code=code, category=cat, unit=unit, is_active=active,
            total_quantity=int(q), total_reserved=int(r), total_available=int(q) - int(r), expired_quantity=int(e),
            usable_available=int(q) - int(r) - int(ea), location_count=int(lc), batch_count=int(bc),
            nearest_expiry=ne, locations=per_location.get(rid, []),
        ))
    return result


def list_expiring(
    db: Session,
    *,
    days: int,
    location_id: int | None = None,
    category: ResourceCategory | None = None,
    resource_id: int | None = None,
    limit: int = 200,
) -> list[ExpiringItem]:
    today = date.today()
    q = _balance_query(
        location_id=location_id, category=category, resource_id=resource_id,
        expiring_before=today + timedelta(days=days),
    )
    rows = db.scalars(q.order_by(Batch.expiry_date, Resource.name).limit(limit)).all()
    items = []
    for b in rows:
        base = BalanceRead.from_model(b, today)
        items.append(ExpiringItem(**base.model_dump(), days_to_expiry=(b.batch.expiry_date - today).days))
    return items


def list_movements(
    db: Session,
    *,
    resource_id: int | None = None,
    location_id: int | None = None,
    movement_type: MovementType | None = None,
    category: ResourceCategory | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    limit: int = 100,
    offset: int = 0,
) -> tuple[list[MovementRead], int]:
    q = select(StockMovement).join(Resource, StockMovement.resource_id == Resource.id)
    conds = []
    if resource_id is not None:
        conds.append(StockMovement.resource_id == resource_id)
    if location_id is not None:
        conds.append(StockMovement.location_id == location_id)
    if movement_type is not None:
        conds.append(StockMovement.movement_type == movement_type)
    if category is not None:
        conds.append(Resource.category == category)
    if date_from is not None:
        conds.append(StockMovement.created_at >= datetime.combine(date_from, datetime.min.time()))
    if date_to is not None:
        conds.append(StockMovement.created_at < datetime.combine(date_to + timedelta(days=1), datetime.min.time()))
    if conds:
        q = q.where(and_(*conds))
    total = db.scalar(select(func.count()).select_from(q.with_only_columns(StockMovement.id).subquery()))
    rows = db.scalars(q.order_by(StockMovement.created_at.desc(), StockMovement.id.desc()).limit(limit).offset(offset)).all()
    return [MovementRead.from_model(m) for m in rows], total or 0


def stock_by_location(db: Session, resource_id: int) -> dict[int, tuple[int, int]]:
    """{location_id: (quantity, reserved)} for a resource (non-expired and expired together)."""
    rows = db.execute(
        select(
            InventoryBalance.location_id,
            func.coalesce(func.sum(InventoryBalance.quantity), 0),
            func.coalesce(func.sum(InventoryBalance.reserved_quantity), 0),
        )
        .where(InventoryBalance.resource_id == resource_id)
        .group_by(InventoryBalance.location_id)
    ).all()
    return {loc: (int(q), int(r)) for loc, q, r in rows}


def consumption_after(db: Session, resource_id: int, as_of: date) -> dict[tuple[int, int | None], int]:
    """{(location_id, batch_id): units consumed on days after `as_of`} (by the consumption record's date).

    The planning snapshot adds these back: it is the stock at the end of the cutoff day plus every non-consumption
    movement recorded since (receipts, transfers, adjustments). Consumption after the cutoff is left out because
    the forecast's day 0 covers it."""
    rows = db.execute(
        select(StockMovement.location_id, StockMovement.batch_id, func.sum(-StockMovement.quantity))
        .join(ConsumptionRecord, ConsumptionRecord.stock_movement_id == StockMovement.id)
        .where(StockMovement.resource_id == resource_id, ConsumptionRecord.date > as_of)
        .group_by(StockMovement.location_id, StockMovement.batch_id)
    ).all()
    return {(loc, b): int(q) for loc, b, q in rows if q}


def usable_available_by_location(
    db: Session, resource_id: int, as_of: date | None = None, *, planning_snapshot: bool = False
) -> dict[int, int]:
    """{location_id: available quantity excluding expired batches}. planning_snapshot=True adds back consumption
    recorded for days after `as_of` (see consumption_after)."""
    as_of = as_of or date.today()
    rows = db.execute(
        select(
            InventoryBalance.location_id,
            InventoryBalance.batch_id,
            InventoryBalance.quantity - InventoryBalance.reserved_quantity,
        )
        .outerjoin(Batch, InventoryBalance.batch_id == Batch.id)
        .where(
            InventoryBalance.resource_id == resource_id,
            or_(Batch.id.is_(None), Batch.expiry_date.is_(None), Batch.expiry_date >= as_of),
        )
    ).all()
    later = consumption_after(db, resource_id, as_of) if planning_snapshot else {}
    out: dict[int, int] = {}
    for loc, batch_id, a in rows:
        out[loc] = out.get(loc, 0) + int(a) + later.get((loc, batch_id), 0)
    return out


def ledger_mismatches(db: Session) -> list[dict]:
    """Consistency check: balances whose quantity differs from the sum of their movements."""
    mv = (
        select(
            StockMovement.location_id.label("location_id"),
            StockMovement.resource_id.label("resource_id"),
            StockMovement.batch_id.label("batch_id"),
            func.sum(StockMovement.quantity).label("total"),
        )
        .group_by(StockMovement.location_id, StockMovement.resource_id, StockMovement.batch_id)
        .subquery()
    )
    q = (
        select(InventoryBalance.id, InventoryBalance.quantity, mv.c.total)
        .outerjoin(
            mv,
            and_(
                mv.c.location_id == InventoryBalance.location_id,
                mv.c.resource_id == InventoryBalance.resource_id,
                mv.c.batch_id.is_not_distinct_from(InventoryBalance.batch_id),
            ),
        )
        .where(InventoryBalance.quantity != func.coalesce(mv.c.total, 0))
    )
    return [{"balance_id": i, "quantity": q_, "movements_sum": t} for i, q_, t in db.execute(q).all()]


def locations_of_org(db: Session, organization_id: int) -> list[Location]:
    return list(db.scalars(select(Location).where(Location.organization_id == organization_id)).all())
