from datetime import date, datetime
from decimal import Decimal

from pydantic import BaseModel, Field

from app.models.enums import PurchaseRequestStatus


class PurchaseRequestCreate(BaseModel):
    resource_id: int
    quantity: int = Field(gt=0)
    location_id: int | None = Field(default=None, description="Local users: always their own location (may be omitted).")
    needed_by: date | None = None
    note: str | None = Field(default=None, max_length=2000)
    alert_id: int | None = Field(default=None, description="The alert this request answers (same resource and location).")


class OrderRequestTemplate(BaseModel):
    """A prefilled order request for an alert. No prices or suppliers (local users must not see them)."""

    alert_id: int
    alert_title: str
    resource_id: int
    resource_name: str
    unit: str
    location_id: int
    location_name: str
    quantity: int | None
    quantity_basis: str | None = Field(description="'recommendation', 'safety_stock' or null (enter it yourself).")
    needed_by: date | None
    note: str
    existing_request_id: int | None = Field(description="A request for this resource here is already waiting.")


class _Versioned(BaseModel):
    version: int = Field(description="The version the client read; a stale one gives 409.")


class PurchaseRequestCancel(_Versioned):
    pass


class PurchaseRequestApprove(_Versioned):
    supplier_id: int = Field(description="Must have a current offer for the resource.")
    quantity: int | None = Field(default=None, gt=0, description="Defaults to the requested quantity.")
    unit_price: Decimal | None = Field(default=None, ge=0, max_digits=12, decimal_places=2,
                                       description="Defaults to the supplier's current offer.")
    expected_date: date | None = Field(default=None, description="Defaults to today + the offer's lead time.")
    review_note: str | None = Field(default=None, max_length=2000)


class PurchaseRequestReject(_Versioned):
    review_note: str = Field(min_length=3, max_length=2000, description="Reason (required).")


class PurchaseRequestRead(BaseModel):
    id: int
    location_id: int
    location_name: str
    resource_id: int
    resource_name: str
    unit: str
    quantity: int
    needed_by: date | None
    note: str | None
    status: PurchaseRequestStatus
    requested_by_user_id: int | None
    requested_by_name: str | None
    reviewed_by_name: str | None
    reviewed_at: datetime | None
    review_note: str | None
    purchase_order_id: int | None
    alert_id: int | None
    created_at: datetime
    updated_at: datetime  # for CANCELLED: when it was cancelled
    version: int

    @classmethod
    def from_model(cls, r) -> "PurchaseRequestRead":
        return cls(
            id=r.id, location_id=r.location_id, location_name=r.location.name, resource_id=r.resource_id,
            resource_name=r.resource.name, unit=r.resource.unit, quantity=r.quantity, needed_by=r.needed_by,
            note=r.note, status=r.status, requested_by_user_id=r.requested_by_user_id,
            requested_by_name=r.requested_by.full_name if r.requested_by else None,
            reviewed_by_name=r.reviewed_by.full_name if r.reviewed_by else None, reviewed_at=r.reviewed_at,
            review_note=r.review_note, purchase_order_id=r.purchase_order_id, alert_id=r.alert_id, created_at=r.created_at, updated_at=r.updated_at, version=r.version,
        )
