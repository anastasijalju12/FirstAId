from fastapi import APIRouter, status

from app.api.deps import DB
from app.schemas.suppliers import OfferCreate, OfferRead, SupplierCreate, SupplierRead
from app.services import procurement_service
from app.services.lookup import get_supplier

router = APIRouter(tags=["suppliers"])


@router.get("/suppliers", response_model=list[SupplierRead])
def list_suppliers(
    db: DB, is_active: bool | None = None, include_removed: bool = False, search: str | None = None
):
    """Active suppliers by default; include_removed=true lists removed ones too (or filter with is_active)."""
    if is_active is None and not include_removed:
        is_active = True
    return procurement_service.list_suppliers(db, is_active=is_active, search=search)


@router.post("/suppliers", response_model=SupplierRead, status_code=status.HTTP_201_CREATED)
def create_supplier(data: SupplierCreate, db: DB):
    return procurement_service.create_supplier(db, data)


@router.get("/suppliers/{supplier_id}", response_model=SupplierRead)
def supplier_detail(supplier_id: int, db: DB):
    return get_supplier(db, supplier_id)


@router.delete("/suppliers/{supplier_id}", response_model=SupplierRead)
def remove_supplier(supplier_id: int, db: DB):
    """Soft delete: hidden from lists and pickers, kept in history. 409 while it has open orders or deliveries."""
    return procurement_service.remove_supplier(db, supplier_id)


@router.post("/suppliers/{supplier_id}/restore", response_model=SupplierRead)
def restore_supplier(supplier_id: int, db: DB):
    return procurement_service.restore_supplier(db, supplier_id)


@router.get("/supplier-offers", response_model=list[OfferRead])
def list_offers(
    db: DB,
    resource_id: int | None = None,
    supplier_id: int | None = None,
    current_only: bool = True,
    include_removed_suppliers: bool = False,
):
    """current_only=true returns only the current offer per (supplier, resource); removed (withdrawn) offers and
    offers of removed suppliers are not current. current_only=false returns the whole history."""
    return procurement_service.list_offers(
        db, resource_id=resource_id, supplier_id=supplier_id, current_only=current_only,
        include_removed_suppliers=include_removed_suppliers,
    )


@router.post("/supplier-offers", response_model=OfferRead, status_code=status.HTTP_201_CREATED)
def create_offer(data: OfferCreate, db: DB):
    """Adds a new offer; it becomes the current offer of that supplier for the resource."""
    return procurement_service.create_offer(db, data)


@router.delete("/supplier-offers/{offer_id}", response_model=OfferRead)
def withdraw_offer(offer_id: int, db: DB):
    """Remove an offer: no longer current (not used for recommendations or orders), kept in history."""
    return procurement_service.withdraw_offer(db, offer_id)
