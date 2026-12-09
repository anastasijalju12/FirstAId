from fastapi import APIRouter, status

from app.api.deps import DB
from app.schemas.suppliers import OfferCreate, OfferRead, SupplierCreate, SupplierRead
from app.services import procurement_service
from app.services.lookup import get_supplier

router = APIRouter(tags=["suppliers"])


@router.get("/suppliers", response_model=list[SupplierRead])
def list_suppliers(db: DB, is_active: bool | None = None, search: str | None = None):
    return procurement_service.list_suppliers(db, is_active=is_active, search=search)


@router.post("/suppliers", response_model=SupplierRead, status_code=status.HTTP_201_CREATED)
def create_supplier(data: SupplierCreate, db: DB):
    return procurement_service.create_supplier(db, data)


@router.get("/suppliers/{supplier_id}", response_model=SupplierRead)
def supplier_detail(supplier_id: int, db: DB):
    return get_supplier(db, supplier_id)


@router.get("/supplier-offers", response_model=list[OfferRead])
def list_offers(
    db: DB, resource_id: int | None = None, supplier_id: int | None = None, current_only: bool = True
):
    """current_only=true returns only the latest offer per (supplier, resource)."""
    return procurement_service.list_offers(
        db, resource_id=resource_id, supplier_id=supplier_id, current_only=current_only
    )


@router.post("/supplier-offers", response_model=OfferRead, status_code=status.HTTP_201_CREATED)
def create_offer(data: OfferCreate, db: DB):
    """Adds a new offer; it becomes the current offer of that supplier for the resource."""
    return procurement_service.create_offer(db, data)
