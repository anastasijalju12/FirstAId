from fastapi import APIRouter, Query, Response, status

from app.api.deps import DB, Limit, Offset, refresh_alerts, set_total
from app.models.enums import PurchaseOrderStatus
from app.schemas.procurement import PurchaseOrderCreate, PurchaseOrderRead
from app.services import procurement_service

router = APIRouter(prefix="/procurement", tags=["procurement"])


@router.get("", response_model=list[PurchaseOrderRead])
def list_purchase_orders(
    db: DB,
    response: Response,
    status_: PurchaseOrderStatus | None = Query(default=None, alias="status"),
    supplier_id: int | None = None,
    limit: Limit = 100,
    offset: Offset = 0,
):
    items, total = procurement_service.list_purchase_orders(
        db, status=status_, supplier_id=supplier_id, limit=limit, offset=offset
    )
    set_total(response, total)
    return items


@router.post("", response_model=PurchaseOrderRead, status_code=status.HTTP_201_CREATED)
def create_purchase_order(data: PurchaseOrderCreate, db: DB):
    """Create a purchase order (status ORDERED) with one expected delivery per item. No stock change."""
    result = procurement_service.create_purchase_order(db, data)
    refresh_alerts(db)
    return result


@router.get("/{po_id}", response_model=PurchaseOrderRead)
def purchase_order_detail(po_id: int, db: DB):
    return procurement_service.get_purchase_order(db, po_id)
