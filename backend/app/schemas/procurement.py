from datetime import date, datetime
from decimal import Decimal

from pydantic import BaseModel, Field

from app.models.enums import DeliveryStatus, PurchaseOrderStatus
from app.models.procurement import ExpectedDelivery, PurchaseOrder


class DeliveryCreate(BaseModel):
    supplier_id: int
    resource_id: int
    destination_location_id: int
    quantity: int = Field(gt=0)
    expected_date: date
    ordered_at: datetime | None = None
    status: DeliveryStatus = Field(default=DeliveryStatus.PENDING, description="PENDING or IN_TRANSIT")
    note: str | None = None


class DeliveryUpdate(BaseModel):
    status: DeliveryStatus | None = Field(
        default=None, description="PENDING, IN_TRANSIT, DELAYED or CANCELLED. Use /receive to receive."
    )
    expected_date: date | None = None
    note: str | None = None


class DeliveryReceive(BaseModel):
    received_quantity: int | None = Field(default=None, gt=0, description="Defaults to the expected quantity.")
    batch_number: str | None = Field(default=None, min_length=1, max_length=64)
    expiry_date: date | None = None
    unit_cost: Decimal | None = Field(default=None, ge=0, max_digits=12, decimal_places=2)
    note: str | None = None


class DeliveryRead(BaseModel):
    id: int
    supplier_id: int
    supplier_name: str
    resource_id: int
    resource_name: str
    unit: str
    destination_location_id: int
    destination_location_name: str
    purchase_order_item_id: int | None
    purchase_order_id: int | None
    quantity: int
    received_quantity: int | None
    ordered_at: datetime
    expected_date: date
    actual_received_at: datetime | None
    status: DeliveryStatus
    is_overdue: bool
    note: str | None
    received_by_name: str | None = None

    @classmethod
    def from_model(cls, d: ExpectedDelivery, today: date | None = None) -> "DeliveryRead":
        today = today or date.today()
        return cls(
            id=d.id,
            supplier_id=d.supplier_id,
            supplier_name=d.supplier.name,
            resource_id=d.resource_id,
            resource_name=d.resource.name,
            unit=d.resource.unit,
            destination_location_id=d.destination_location_id,
            destination_location_name=d.destination_location.name,
            purchase_order_item_id=d.purchase_order_item_id,
            purchase_order_id=d.purchase_order_item.purchase_order_id if d.purchase_order_item else None,
            quantity=d.quantity,
            received_quantity=d.received_quantity,
            ordered_at=d.ordered_at,
            expected_date=d.expected_date,
            actual_received_at=d.actual_received_at,
            received_by_name=d.received_by.full_name if d.received_by else None,
            status=d.status,
            is_overdue=d.status
            in (DeliveryStatus.PENDING, DeliveryStatus.IN_TRANSIT, DeliveryStatus.DELAYED)
            and d.expected_date < today,
            note=d.note,
        )


class PurchaseOrderItemCreate(BaseModel):
    resource_id: int
    destination_location_id: int
    quantity: int = Field(gt=0)
    unit_price: Decimal | None = Field(
        default=None, ge=0, max_digits=12, decimal_places=2, description="Defaults to the supplier's current offer."
    )
    expected_date: date | None = Field(
        default=None, description="Defaults to today + the offer's lead time (or 7 days without an offer)."
    )


class PurchaseOrderCreate(BaseModel):
    supplier_id: int
    note: str | None = None
    items: list[PurchaseOrderItemCreate] = Field(min_length=1)


class PurchaseOrderItemRead(BaseModel):
    id: int
    resource_id: int
    resource_name: str
    unit: str
    destination_location_id: int
    quantity: int
    unit_price: float | None
    deliveries: list[DeliveryRead]


class PurchaseOrderRead(BaseModel):
    id: int
    supplier_id: int
    supplier_name: str
    status: PurchaseOrderStatus
    recommendation_id: int | None
    note: str | None
    total_cost: float | None
    created_at: datetime
    created_by_name: str | None = None
    updated_at: datetime
    items: list[PurchaseOrderItemRead]

    @classmethod
    def from_model(cls, po: PurchaseOrder) -> "PurchaseOrderRead":
        items = [
            PurchaseOrderItemRead(
                id=i.id,
                resource_id=i.resource_id,
                resource_name=i.resource.name,
                unit=i.resource.unit,
                destination_location_id=i.destination_location_id,
                quantity=i.quantity,
                unit_price=float(i.unit_price) if i.unit_price is not None else None,
                deliveries=[DeliveryRead.from_model(d) for d in i.deliveries],
            )
            for i in po.items
        ]
        total = None
        if po.items and all(i.unit_price is not None for i in po.items):
            total = float(sum(i.unit_price * i.quantity for i in po.items))
        return cls(
            id=po.id,
            supplier_id=po.supplier_id,
            supplier_name=po.supplier.name,
            status=po.status,
            recommendation_id=po.recommendation_id,
            note=po.note,
            total_cost=total,
            created_by_name=po.created_by.full_name if po.created_by else None,
            created_at=po.created_at,
            updated_at=po.updated_at,
            items=items,
        )
