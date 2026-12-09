from datetime import datetime
from decimal import Decimal

from pydantic import BaseModel, EmailStr, Field

from app.models.supplier import SupplierOffer
from app.schemas.common import ORMModel


class SupplierCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    tax_id: str | None = Field(default=None, min_length=1, max_length=32)
    email: EmailStr | None = None
    phone: str | None = Field(default=None, max_length=50)
    address: str | None = Field(default=None, max_length=300)
    is_active: bool = True


class SupplierRead(ORMModel):
    version: int = 1
    id: int
    name: str
    tax_id: str | None
    email: str | None
    phone: str | None
    address: str | None
    is_active: bool


class OfferCreate(BaseModel):
    supplier_id: int
    resource_id: int
    unit_price: Decimal = Field(ge=0, max_digits=12, decimal_places=2)
    available_quantity: int | None = Field(default=None, ge=0, description="NULL = not stated by supplier")
    lead_time_days: int = Field(ge=0, le=365)
    minimum_order_quantity: int = Field(default=1, ge=1)


class OfferRead(BaseModel):
    id: int
    version: int = 1
    supplier_id: int
    supplier_name: str
    resource_id: int
    unit_price: float
    available_quantity: int | None
    lead_time_days: int
    minimum_order_quantity: int
    last_updated_at: datetime
    withdrawn_at: datetime | None = None
    is_current: bool = True

    @classmethod
    def from_model(cls, o: SupplierOffer, is_current: bool = True) -> "OfferRead":
        return cls(
            id=o.id,
            version=o.version,
            supplier_id=o.supplier_id,
            supplier_name=o.supplier.name,
            resource_id=o.resource_id,
            unit_price=float(o.unit_price),
            available_quantity=o.available_quantity,
            lead_time_days=o.lead_time_days,
            minimum_order_quantity=o.minimum_order_quantity,
            last_updated_at=o.last_updated_at,
            withdrawn_at=o.withdrawn_at,
            is_current=is_current,
        )
