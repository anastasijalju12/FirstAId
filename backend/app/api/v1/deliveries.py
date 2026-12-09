from fastapi import APIRouter, Depends, Query, Response, status
from pydantic import BaseModel

from app.api.auth import CurrentUser, require_admin, require_own_location, scope_location
from app.api.deps import DB, Limit, Offset, refresh_alerts, set_total
from app.models.enums import DeliveryStatus
from app.schemas.inventory import OperationResult
from app.schemas.procurement import DeliveryCreate, DeliveryRead, DeliveryReceive, DeliveryUpdate
from app.services import procurement_service

router = APIRouter(prefix="/deliveries", tags=["deliveries"])


class DeliveryReceiptResult(BaseModel):
    delivery: DeliveryRead
    stock: OperationResult


@router.get("", response_model=list[DeliveryRead])
def list_deliveries(
    db: DB,
    user: CurrentUser,
    response: Response,
    status_: DeliveryStatus | None = Query(default=None, alias="status"),
    open_only: bool = False,
    supplier_id: int | None = None,
    resource_id: int | None = None,
    location_id: int | None = None,
    limit: Limit = 100,
    offset: Offset = 0,
):
    items, total = procurement_service.list_deliveries(
        db,
        status=status_,
        open_only=open_only,
        supplier_id=supplier_id,
        resource_id=resource_id,
        location_id=scope_location(user, location_id),
        limit=limit,
        offset=offset,
    )
    set_total(response, total)
    return items


@router.post("", response_model=DeliveryRead, status_code=status.HTTP_201_CREATED,
             dependencies=[Depends(require_admin)])
def create_delivery(data: DeliveryCreate, db: DB):
    """Record an expected delivery (not stock)."""
    result = procurement_service.create_delivery(db, data)
    refresh_alerts(db)
    return result


@router.get("/{delivery_id}", response_model=DeliveryRead)
def delivery_detail(delivery_id: int, db: DB, user: CurrentUser):
    d = procurement_service.get_delivery(db, delivery_id)
    require_own_location(user, d.destination_location_id, f"Delivery {delivery_id}")
    return d


@router.patch("/{delivery_id}", response_model=DeliveryRead, dependencies=[Depends(require_admin)])
def update_delivery(delivery_id: int, data: DeliveryUpdate, db: DB):
    result = procurement_service.update_delivery(db, delivery_id, data)
    refresh_alerts(db)
    return result


@router.post("/{delivery_id}/receive", response_model=DeliveryReceiptResult, status_code=status.HTTP_201_CREATED)
def receive_delivery(delivery_id: int, data: DeliveryReceive, db: DB, user: CurrentUser):
    """Local users: only deliveries to their own location, and without a unit cost (prices are admin-only).
    Physical receipt: stock + RECEIPT movement + delivery status in one transaction.
    A delivery can be received only once (409 on a second attempt)."""
    if not user.is_admin:
        require_own_location(user, procurement_service.get_delivery(db, delivery_id).destination_location_id,
                             f"Delivery {delivery_id}")
        data = data.model_copy(update={"unit_cost": None})
    delivery, stock = procurement_service.receive_delivery(db, delivery_id, data)
    refresh_alerts(db)
    return DeliveryReceiptResult(delivery=delivery, stock=stock)
