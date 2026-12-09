from datetime import datetime
from decimal import Decimal

from sqlalchemy import CheckConstraint, ForeignKey, Index, Numeric, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base, utcnow


class Supplier(Base):
    __tablename__ = "suppliers"

    id: Mapped[int] = mapped_column(primary_key=True)
    # Optimistic locking: every UPDATE checks and bumps it; a client sending an older value gets 409.
    version: Mapped[int] = mapped_column(default=1, server_default="1")
    __mapper_args__ = {"version_id_col": version}
    name: Mapped[str] = mapped_column(String(200))
    tax_id: Mapped[str | None] = mapped_column(String(32), unique=True)
    email: Mapped[str | None] = mapped_column(String(200))
    phone: Mapped[str | None] = mapped_column(String(50))
    address: Mapped[str | None] = mapped_column(String(300))
    is_active: Mapped[bool] = mapped_column(default=True)


class SupplierOffer(Base):
    """A supplier's price/lead time for a resource. Several offers per (supplier, resource) may exist
    over time; the one with the latest last_updated_at is the current offer, unless it was withdrawn
    (withdrawn_at set): then the pair has no current offer until a new one is entered."""

    __tablename__ = "supplier_offers"
    __table_args__ = (
        CheckConstraint("unit_price >= 0", name="unit_price_non_negative"),
        CheckConstraint("available_quantity IS NULL OR available_quantity >= 0", name="available_non_negative"),
        CheckConstraint("lead_time_days >= 0", name="lead_time_non_negative"),
        CheckConstraint("minimum_order_quantity >= 1", name="moq_positive"),
        Index("ix_supplier_offers_resource_supplier", "resource_id", "supplier_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    # Optimistic locking: every UPDATE checks and bumps it; a client sending an older value gets 409.
    version: Mapped[int] = mapped_column(default=1, server_default="1")
    __mapper_args__ = {"version_id_col": version}
    supplier_id: Mapped[int] = mapped_column(ForeignKey("suppliers.id"))
    resource_id: Mapped[int] = mapped_column(ForeignKey("resources.id"))
    unit_price: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    available_quantity: Mapped[int | None]
    lead_time_days: Mapped[int]
    minimum_order_quantity: Mapped[int] = mapped_column(default=1)
    last_updated_at: Mapped[datetime] = mapped_column(default=utcnow)
    withdrawn_at: Mapped[datetime | None] = mapped_column(default=None)

    supplier: Mapped[Supplier] = relationship(lazy="joined")
