from datetime import datetime

from sqlalchemy import CheckConstraint, ForeignKey, Index, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base, utcnow


class InventoryBalance(Base):
    """Current stock per (location, resource, batch). batch_id is NULL for resources without batches.

    Only app.services.inventory_service writes to this table, always together with a stock_movements
    row in the same transaction. CHECK constraints make negative stock impossible at the DB level.
    """

    __tablename__ = "inventory_balances"
    __table_args__ = (
        UniqueConstraint("location_id", "resource_id", "batch_id", postgresql_nulls_not_distinct=True),
        CheckConstraint("quantity >= 0", name="quantity_non_negative"),
        CheckConstraint("reserved_quantity >= 0", name="reserved_non_negative"),
        CheckConstraint("reserved_quantity <= quantity", name="reserved_le_quantity"),
        Index("ix_inventory_balances_resource_location", "resource_id", "location_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    location_id: Mapped[int] = mapped_column(ForeignKey("locations.id"))
    resource_id: Mapped[int] = mapped_column(ForeignKey("resources.id"))
    batch_id: Mapped[int | None] = mapped_column(ForeignKey("batches.id"), index=True)
    quantity: Mapped[int] = mapped_column(default=0)
    reserved_quantity: Mapped[int] = mapped_column(default=0)
    updated_at: Mapped[datetime] = mapped_column(default=utcnow, onupdate=utcnow)

    resource: Mapped["Resource"] = relationship(lazy="joined")  # noqa: F821
    location: Mapped["Location"] = relationship(lazy="joined")  # noqa: F821
    batch: Mapped["Batch | None"] = relationship(lazy="joined")  # noqa: F821

    @property
    def available_quantity(self) -> int:
        return self.quantity - self.reserved_quantity
