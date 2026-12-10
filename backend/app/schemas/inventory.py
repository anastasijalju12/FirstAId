from datetime import date, datetime
from decimal import Decimal

from pydantic import BaseModel, Field, model_validator

from app.models.enums import MovementType, ResourceCategory
from app.models.inventory import InventoryBalance
from app.models.stock_movement import StockMovement


class BalanceRead(BaseModel):
    id: int
    location_id: int
    location_name: str
    resource_id: int
    resource_name: str
    resource_code: str
    category: ResourceCategory
    unit: str
    batch_id: int | None
    batch_number: str | None
    expiry_date: date | None
    unit_cost: float | None
    quantity: int
    reserved_quantity: int
    available_quantity: int
    is_expired: bool
    updated_at: datetime
    use_first: bool = Field(
        default=False,
        description="FEFO: this is the batch automatic consumption takes next at this location "
                    "(set only when the location holds 2+ usable batches of the resource).",
    )

    @classmethod
    def from_model(cls, b: InventoryBalance, today: date | None = None) -> "BalanceRead":
        today = today or date.today()
        expiry = b.batch.expiry_date if b.batch else None
        return cls(
            id=b.id,
            location_id=b.location_id,
            location_name=b.location.name,
            resource_id=b.resource_id,
            resource_name=b.resource.name,
            resource_code=b.resource.code,
            category=b.resource.category,
            unit=b.resource.unit,
            batch_id=b.batch_id,
            batch_number=b.batch.batch_number if b.batch else None,
            expiry_date=expiry,
            unit_cost=float(b.batch.unit_cost) if b.batch and b.batch.unit_cost is not None else None,
            quantity=b.quantity,
            reserved_quantity=b.reserved_quantity,
            available_quantity=b.available_quantity,
            is_expired=expiry is not None and expiry < today,
            updated_at=b.updated_at,
        )


class ExpiringItem(BalanceRead):
    days_to_expiry: int


class LocationTotal(BaseModel):
    location_id: int
    location_name: str
    quantity: int
    reserved_quantity: int
    available_quantity: int
    expired_quantity: int
    batch_count: int
    nearest_expiry: date | None


class ResourceSummary(BaseModel):
    """Totals of one resource over all its batches (and locations, unless filtered by location)."""

    resource_id: int
    resource_name: str
    resource_code: str
    category: ResourceCategory
    unit: str
    is_active: bool
    total_quantity: int
    total_reserved: int
    total_available: int
    expired_quantity: int = Field(description="Physical stock in batches past their expiry date.")
    usable_available: int = Field(description="Available stock excluding expired batches.")
    location_count: int
    batch_count: int
    nearest_expiry: date | None = Field(description="Earliest expiry among non-expired batches in stock.")
    locations: list[LocationTotal]


class MovementRead(BaseModel):
    id: int
    resource_id: int
    resource_name: str
    batch_id: int | None
    batch_number: str | None
    location_id: int
    location_name: str
    movement_type: MovementType
    quantity: int
    reference_type: str | None
    reference_id: int | None
    operation_id: str
    document_number: str | None
    note: str | None
    created_at: datetime
    created_by_name: str | None = None  # None: recorded by the system, the seed or before logins existed

    @classmethod
    def from_model(cls, m: StockMovement) -> "MovementRead":
        return cls(
            id=m.id,
            resource_id=m.resource_id,
            resource_name=m.resource.name,
            batch_id=m.batch_id,
            batch_number=m.batch.batch_number if m.batch else None,
            location_id=m.location_id,
            location_name=m.location.name,
            movement_type=m.movement_type,
            quantity=m.quantity,
            reference_type=m.reference_type,
            reference_id=m.reference_id,
            operation_id=m.operation_id,
            document_number=m.document_number,
            note=m.note,
            created_at=m.created_at,
            created_by_name=m.created_by.full_name if m.created_by else None,
        )


class OperationResult(BaseModel):
    """Result of a stock operation: the movements written and the balances after the operation."""

    operation_id: str
    movements: list[MovementRead]
    balances: list[BalanceRead]


class ResourceStock(BaseModel):
    resource_id: int
    resource_name: str
    category: ResourceCategory
    unit: str
    total_quantity: int
    total_reserved: int
    total_available: int
    balances: list[BalanceRead]


class ReceiptCreate(BaseModel):
    resource_id: int
    location_id: int
    quantity: int = Field(gt=0)
    batch_number: str | None = Field(default=None, min_length=1, max_length=64)
    expiry_date: date | None = None
    supplier_id: int | None = None
    unit_cost: Decimal | None = Field(default=None, ge=0, max_digits=12, decimal_places=2)
    document_number: str | None = Field(
        default=None, min_length=1, max_length=64, description="Supplier delivery-note number; must be unique."
    )
    note: str | None = None


class ConsumptionCreate(BaseModel):
    resource_id: int
    location_id: int
    quantity: int = Field(gt=0)
    batch_id: int | None = Field(default=None, description="Omit to consume FEFO (first expiry, first out).")
    consumption_date: date | None = Field(default=None, description="Defaults to today; cannot be in the future.")
    note: str | None = None


class TransferCreate(BaseModel):
    resource_id: int
    from_location_id: int
    to_location_id: int
    quantity: int = Field(gt=0)
    batch_id: int | None = Field(default=None, description="Omit to transfer FEFO.")
    recommendation_id: int | None = Field(
        default=None, description="Accepted TRANSFER recommendation this transfer executes (marks it COMPLETED)."
    )
    note: str | None = None

    @model_validator(mode="after")
    def _different_locations(self) -> "TransferCreate":
        if self.from_location_id == self.to_location_id:
            raise ValueError("from_location_id and to_location_id must differ")
        return self


class AdjustmentCreate(BaseModel):
    resource_id: int
    location_id: int
    batch_id: int | None = None
    quantity_change: int = Field(description="Signed change: positive adds stock, negative removes it.")
    note: str = Field(min_length=3, description="Reason for the correction (required).")

    @model_validator(mode="after")
    def _non_zero(self) -> "AdjustmentCreate":
        if self.quantity_change == 0:
            raise ValueError("quantity_change must not be 0")
        return self


class ExpiredWriteOffRequest(BaseModel):
    """Which expired stock to write off. All filters optional; a local user is always limited to their location."""

    location_id: int | None = None
    resource_id: int | None = None
    batch_ids: list[int] | None = Field(default=None, description="Only these batches (still only expired ones).")


class ExpiredWriteOffItem(BaseModel):
    resource_id: int
    resource_name: str
    unit: str
    location_id: int
    location_name: str
    batch_id: int
    batch_number: str
    expiry_date: date
    quantity: int = Field(description="Unreserved quantity written off (or to be written off, in a preview).")
    reserved_kept: int = Field(description="Reserved quantity left untouched (release the reservation first).")


class ExpiredWriteOffResult(BaseModel):
    dry_run: bool
    operation_id: str | None = Field(description="Null in a preview or when there was nothing to write off.")
    items: list[ExpiredWriteOffItem]
    total_quantity: int
    reserved_kept_total: int
