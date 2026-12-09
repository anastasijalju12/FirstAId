from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import CheckConstraint, ForeignKey, Numeric, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.context import acting_user_id
from app.core.database import Base, utcnow
from app.models.enums import DeliveryStatus, PurchaseOrderStatus, db_enum


class PurchaseOrder(Base):
    __tablename__ = "purchase_orders"

    id: Mapped[int] = mapped_column(primary_key=True)
    supplier_id: Mapped[int] = mapped_column(ForeignKey("suppliers.id"), index=True)
    status: Mapped[PurchaseOrderStatus] = mapped_column(
        db_enum(PurchaseOrderStatus, "purchase_order_status"), default=PurchaseOrderStatus.ORDERED, index=True
    )
    recommendation_id: Mapped[int | None] = mapped_column(ForeignKey("recommendations.id"), unique=True)
    note: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    created_by_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), default=acting_user_id)
    created_by: Mapped["User | None"] = relationship(foreign_keys=[created_by_user_id], lazy="joined")  # noqa: F821
    updated_at: Mapped[datetime] = mapped_column(default=utcnow, onupdate=utcnow)

    supplier: Mapped["Supplier"] = relationship(lazy="joined")  # noqa: F821
    items: Mapped[list["PurchaseOrderItem"]] = relationship(
        back_populates="purchase_order", lazy="selectin", order_by="PurchaseOrderItem.id"
    )


class PurchaseOrderItem(Base):
    __tablename__ = "purchase_order_items"
    __table_args__ = (CheckConstraint("quantity > 0", name="quantity_positive"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    purchase_order_id: Mapped[int] = mapped_column(ForeignKey("purchase_orders.id"), index=True)
    resource_id: Mapped[int] = mapped_column(ForeignKey("resources.id"))
    destination_location_id: Mapped[int] = mapped_column(ForeignKey("locations.id"))
    quantity: Mapped[int]
    unit_price: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))

    purchase_order: Mapped[PurchaseOrder] = relationship(back_populates="items")
    resource: Mapped["Resource"] = relationship(lazy="joined")  # noqa: F821
    deliveries: Mapped[list["ExpectedDelivery"]] = relationship(back_populates="purchase_order_item", lazy="selectin")


class ExpectedDelivery(Base):
    """An announced/ordered delivery. NOT physical stock: balances change only on receipt."""

    __tablename__ = "expected_deliveries"
    __table_args__ = (
        CheckConstraint("quantity > 0", name="quantity_positive"),
        CheckConstraint("received_quantity IS NULL OR received_quantity > 0", name="received_positive"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    supplier_id: Mapped[int] = mapped_column(ForeignKey("suppliers.id"), index=True)
    resource_id: Mapped[int] = mapped_column(ForeignKey("resources.id"), index=True)
    destination_location_id: Mapped[int] = mapped_column(ForeignKey("locations.id"))
    purchase_order_item_id: Mapped[int | None] = mapped_column(ForeignKey("purchase_order_items.id"), index=True)
    quantity: Mapped[int]
    received_quantity: Mapped[int | None]
    ordered_at: Mapped[datetime] = mapped_column(default=utcnow)
    expected_date: Mapped[date] = mapped_column(index=True)
    actual_received_at: Mapped[datetime | None]
    received_by_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    received_by: Mapped["User | None"] = relationship(foreign_keys=[received_by_user_id], lazy="joined")  # noqa: F821
    status: Mapped[DeliveryStatus] = mapped_column(
        db_enum(DeliveryStatus, "delivery_status"), default=DeliveryStatus.PENDING, index=True
    )
    note: Mapped[str | None] = mapped_column(Text)

    supplier: Mapped["Supplier"] = relationship(lazy="joined")  # noqa: F821
    resource: Mapped["Resource"] = relationship(lazy="joined")  # noqa: F821
    destination_location: Mapped["Location"] = relationship(lazy="joined")  # noqa: F821
    purchase_order_item: Mapped[PurchaseOrderItem | None] = relationship(back_populates="deliveries")
