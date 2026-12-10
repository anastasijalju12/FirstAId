from datetime import date

from fastapi import APIRouter, Depends, Query, Response, status

from app.api.auth import CurrentUser, Principal, require_admin, require_own_location, scope_location
from app.api.deps import DB, Limit, Offset, refresh_alerts, set_total
from app.core.config import get_settings
from app.models.enums import MovementType, ResourceCategory
from app.schemas.inventory import (
    AdjustmentCreate,
    BalanceRead,
    ConsumptionCreate,
    ExpiredWriteOffRequest,
    ExpiredWriteOffResult,
    ExpiringItem,
    MovementRead,
    OperationResult,
    ReceiptCreate,
    ResourceStock,
    ResourceSummary,
    TransferCreate,
)
from app.services import inventory_service

router = APIRouter(prefix="/inventory", tags=["inventory"])


def _hide_prices(user: Principal, balances):
    """Local users do not see purchase prices (batch unit cost)."""
    if user.is_admin:
        return balances
    return [b.model_copy(update={"unit_cost": None}) for b in balances]


@router.get("", response_model=list[BalanceRead])
def list_inventory(
    db: DB,
    user: CurrentUser,
    response: Response,
    location_id: int | None = None,
    category: ResourceCategory | None = None,
    resource_id: int | None = None,
    search: str | None = Query(default=None, description="Resource name/code or batch number"),
    expiring_before: date | None = None,
    include_zero: bool = False,
    limit: Limit = 100,
    offset: Offset = 0,
):
    items, total = inventory_service.list_balances(
        db,
        location_id=scope_location(user, location_id),
        category=category,
        resource_id=resource_id,
        search=search,
        expiring_before=expiring_before,
        include_zero=include_zero,
        limit=limit,
        offset=offset,
    )
    set_total(response, total)
    return _hide_prices(user, items)


# Static paths are declared before /{resource_id}.
@router.get("/summary", response_model=list[ResourceSummary])
def stock_summary(
    db: DB,
    user: CurrentUser,
    location_id: int | None = None,
    category: ResourceCategory | None = None,
    resource_id: int | None = None,
    search: str | None = Query(default=None, description="Resource name or code"),
    include_inactive: bool = False,
):
    """Total stock per resource across all batches (and locations unless `location_id` is given),
    with a per-location breakdown. Active resources without stock are included with zeros."""
    return inventory_service.stock_summary(
        db, location_id=scope_location(user, location_id), category=category, resource_id=resource_id,
        search=search, include_inactive=include_inactive,
    )


@router.get("/expiring", response_model=list[ExpiringItem])
def list_expiring(
    db: DB,
    user: CurrentUser,
    days: int | None = Query(default=None, ge=0, le=3650, description="Default: EXPIRY_WARNING_DAYS"),
    location_id: int | None = None,
    category: ResourceCategory | None = None,
    resource_id: int | None = None,
):
    """Stock in batches expiring within `days` (already expired batches included, days_to_expiry < 0)."""
    return _hide_prices(user, inventory_service.list_expiring(
        db,
        days=days if days is not None else get_settings().expiry_warning_days,
        location_id=scope_location(user, location_id),
        category=category,
        resource_id=resource_id,
    ))


@router.get("/movements", response_model=list[MovementRead])
def list_movements(
    db: DB,
    user: CurrentUser,
    response: Response,
    resource_id: int | None = None,
    location_id: int | None = None,
    movement_type: MovementType | None = None,
    category: ResourceCategory | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    limit: Limit = 100,
    offset: Offset = 0,
):
    items, total = inventory_service.list_movements(
        db,
        resource_id=resource_id,
        location_id=scope_location(user, location_id),
        movement_type=movement_type,
        category=category,
        date_from=date_from,
        date_to=date_to,
        limit=limit,
        offset=offset,
    )
    set_total(response, total)
    return items


@router.get("/expired-write-off", response_model=ExpiredWriteOffResult)
def preview_expired_write_off(
    db: DB, user: CurrentUser, location_id: int | None = None, resource_id: int | None = None,
    batch_ids: list[int] | None = Query(default=None),
):
    """Preview (nothing changes): the expired stock POST would write off. Local users: their location only."""
    return inventory_service.write_off_expired(
        db, location_id=scope_location(user, location_id), resource_id=resource_id, batch_ids=batch_ids,
        dry_run=True)


@router.get("/{resource_id}", response_model=ResourceStock)
def resource_stock(resource_id: int, db: DB, user: CurrentUser, location_id: int | None = None):
    stock = inventory_service.resource_stock(db, resource_id, scope_location(user, location_id))
    return stock if user.is_admin else stock.model_copy(update={"balances": _hide_prices(user, stock.balances)})


@router.post("/receipts", response_model=OperationResult, status_code=status.HTTP_201_CREATED,
             dependencies=[Depends(require_admin)])
def receive(data: ReceiptCreate, db: DB):
    """Admin only (local users receive expected deliveries instead). Direct receipt of goods. Batch-tracked resources (medicines) need batch_number + expiry_date;
    the batch is created if new. Writes balance + RECEIPT movement in one transaction."""
    result = inventory_service.receive(db, data)
    refresh_alerts(db)
    return result


@router.post("/consumption", response_model=OperationResult, status_code=status.HTTP_201_CREATED)
def consume(data: ConsumptionCreate, db: DB, user: CurrentUser):
    """Local users: only at their own location. Record real consumption. Without batch_id, stock is taken FEFO and may be split across batches."""
    require_own_location(user, data.location_id)
    result = inventory_service.consume(db, data)
    refresh_alerts(db)
    return result


@router.post("/transfers", response_model=OperationResult, status_code=status.HTTP_201_CREATED,
             dependencies=[Depends(require_admin)])
def transfer(data: TransferCreate, db: DB):
    """Admin only. Move stock between locations: TRANSFER_OUT + TRANSFER_IN, never counted as consumption."""
    result = inventory_service.transfer(db, data)
    refresh_alerts(db)
    return result


@router.post("/expired-write-off", response_model=ExpiredWriteOffResult)
def expired_write_off(data: ExpiredWriteOffRequest, db: DB, user: CurrentUser):
    """Writes off the unreserved stock of expired batches (ADJUSTMENT movements "Expired write-off", one
    transaction). Admins: any or all locations; local users: their own location. Calling it again writes off nothing."""
    result = inventory_service.write_off_expired(
        db, location_id=scope_location(user, data.location_id), resource_id=data.resource_id,
        batch_ids=data.batch_ids)
    if result.operation_id:
        refresh_alerts(db)
    return result


@router.post("/adjustments", response_model=OperationResult, status_code=status.HTTP_201_CREATED)
def adjust(data: AdjustmentCreate, db: DB, user: CurrentUser):
    """Local users: only at their own location. Stock correction (e.g. after a count). A reason (note) is required."""
    require_own_location(user, data.location_id)
    result = inventory_service.adjust(db, data)
    refresh_alerts(db)
    return result
