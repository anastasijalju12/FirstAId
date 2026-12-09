from datetime import date

from fastapi import APIRouter, Query, Response, status

from app.api.deps import DB, Limit, Offset, refresh_alerts, set_total
from app.core.config import get_settings
from app.models.enums import MovementType, ResourceCategory
from app.schemas.inventory import (
    AdjustmentCreate,
    BalanceRead,
    ConsumptionCreate,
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


@router.get("", response_model=list[BalanceRead])
def list_inventory(
    db: DB,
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
        location_id=location_id,
        category=category,
        resource_id=resource_id,
        search=search,
        expiring_before=expiring_before,
        include_zero=include_zero,
        limit=limit,
        offset=offset,
    )
    set_total(response, total)
    return items


# Static paths are declared before /{resource_id}.
@router.get("/summary", response_model=list[ResourceSummary])
def stock_summary(
    db: DB,
    location_id: int | None = None,
    category: ResourceCategory | None = None,
    resource_id: int | None = None,
    search: str | None = Query(default=None, description="Resource name or code"),
    include_inactive: bool = False,
):
    """Total stock per resource across all batches (and locations unless `location_id` is given),
    with a per-location breakdown. Active resources without stock are included with zeros."""
    return inventory_service.stock_summary(
        db, location_id=location_id, category=category, resource_id=resource_id, search=search,
        include_inactive=include_inactive,
    )


@router.get("/expiring", response_model=list[ExpiringItem])
def list_expiring(
    db: DB,
    days: int | None = Query(default=None, ge=0, le=3650, description="Default: EXPIRY_WARNING_DAYS"),
    location_id: int | None = None,
    category: ResourceCategory | None = None,
    resource_id: int | None = None,
):
    """Stock in batches expiring within `days` (already expired batches included, days_to_expiry < 0)."""
    return inventory_service.list_expiring(
        db,
        days=days if days is not None else get_settings().expiry_warning_days,
        location_id=location_id,
        category=category,
        resource_id=resource_id,
    )


@router.get("/movements", response_model=list[MovementRead])
def list_movements(
    db: DB,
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
        location_id=location_id,
        movement_type=movement_type,
        category=category,
        date_from=date_from,
        date_to=date_to,
        limit=limit,
        offset=offset,
    )
    set_total(response, total)
    return items


@router.get("/{resource_id}", response_model=ResourceStock)
def resource_stock(resource_id: int, db: DB, location_id: int | None = None):
    return inventory_service.resource_stock(db, resource_id, location_id)


@router.post("/receipts", response_model=OperationResult, status_code=status.HTTP_201_CREATED)
def receive(data: ReceiptCreate, db: DB):
    """Direct receipt of goods. Batch-tracked resources (medicines) need batch_number + expiry_date;
    the batch is created if new. Writes balance + RECEIPT movement in one transaction."""
    result = inventory_service.receive(db, data)
    refresh_alerts(db)
    return result


@router.post("/consumption", response_model=OperationResult, status_code=status.HTTP_201_CREATED)
def consume(data: ConsumptionCreate, db: DB):
    """Record real consumption. Without batch_id, stock is taken FEFO and may be split across batches."""
    result = inventory_service.consume(db, data)
    refresh_alerts(db)
    return result


@router.post("/transfers", response_model=OperationResult, status_code=status.HTTP_201_CREATED)
def transfer(data: TransferCreate, db: DB):
    """Move stock between locations: TRANSFER_OUT + TRANSFER_IN, never counted as consumption."""
    result = inventory_service.transfer(db, data)
    refresh_alerts(db)
    return result


@router.post("/adjustments", response_model=OperationResult, status_code=status.HTTP_201_CREATED)
def adjust(data: AdjustmentCreate, db: DB):
    """Stock correction (e.g. after a count). A reason (note) is required."""
    result = inventory_service.adjust(db, data)
    refresh_alerts(db)
    return result
