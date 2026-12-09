from datetime import datetime

from sqlalchemy import CheckConstraint, ForeignKey, Index, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.context import acting_user_id
from app.core.database import Base, utcnow
from app.models.enums import MovementType, db_enum


class StockMovement(Base):
    """Append-only ledger of stock changes.

    `quantity` is a signed delta: positive adds to the balance, negative removes from it, so for
    every (location, resource, batch) the sum of movement quantities equals the balance quantity.
    A database trigger (see the initial migration) rejects UPDATE and DELETE on this table.
    """

    __tablename__ = "stock_movements"
    __table_args__ = (
        CheckConstraint("quantity <> 0", name="quantity_non_zero"),
        CheckConstraint(
            "(movement_type IN ('RECEIPT','TRANSFER_IN') AND quantity > 0)"
            " OR (movement_type IN ('CONSUMPTION','TRANSFER_OUT') AND quantity < 0)"
            " OR movement_type IN ('ADJUSTMENT','RETURN')",
            name="quantity_sign_matches_type",
        ),
        Index("ix_stock_movements_resource_location_created", "resource_id", "location_id", "created_at"),
        Index(
            "uq_stock_movements_receipt_document",
            "document_number",
            unique=True,
            postgresql_where="document_number IS NOT NULL",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    resource_id: Mapped[int] = mapped_column(ForeignKey("resources.id"))
    batch_id: Mapped[int | None] = mapped_column(ForeignKey("batches.id"))
    location_id: Mapped[int] = mapped_column(ForeignKey("locations.id"), index=True)
    movement_type: Mapped[MovementType] = mapped_column(db_enum(MovementType, "movement_type"), index=True)
    quantity: Mapped[int]
    # What business document caused the movement (e.g. DELIVERY + delivery id, RECOMMENDATION + id).
    reference_type: Mapped[str | None] = mapped_column(String(32))
    reference_id: Mapped[int | None]
    # Groups all movements written by one operation (e.g. both sides of a transfer, FEFO splits).
    operation_id: Mapped[str] = mapped_column(String(36), index=True)
    # Supplier delivery-note number for direct receipts; unique to block duplicate receipts.
    document_number: Mapped[str | None] = mapped_column(String(64))
    note: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(default=utcnow, index=True)
    created_by_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), default=acting_user_id)
    created_by: Mapped["User | None"] = relationship(foreign_keys=[created_by_user_id], lazy="joined")  # noqa: F821

    resource: Mapped["Resource"] = relationship(lazy="joined")  # noqa: F821
    location: Mapped["Location"] = relationship(lazy="joined")  # noqa: F821
    batch: Mapped["Batch | None"] = relationship(lazy="joined")  # noqa: F821
