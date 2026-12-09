from datetime import date, datetime

from sqlalchemy import CheckConstraint, ForeignKey, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.context import acting_user_id
from app.core.database import Base, utcnow
from app.models.enums import PurchaseRequestStatus, db_enum


class PurchaseRequest(Base):
    """An order request from a location (usually a local user) that an admin approves (-> purchase order) or rejects."""

    __tablename__ = "purchase_requests"
    __table_args__ = (CheckConstraint("quantity > 0", name="quantity_positive"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    location_id: Mapped[int] = mapped_column(ForeignKey("locations.id"), index=True)
    resource_id: Mapped[int] = mapped_column(ForeignKey("resources.id"), index=True)
    quantity: Mapped[int]
    needed_by: Mapped[date | None]
    note: Mapped[str | None] = mapped_column(Text)
    status: Mapped[PurchaseRequestStatus] = mapped_column(
        db_enum(PurchaseRequestStatus, "purchase_request_status"), default=PurchaseRequestStatus.SUBMITTED, index=True
    )
    requested_by_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), default=acting_user_id)
    reviewed_by_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    reviewed_at: Mapped[datetime | None]
    review_note: Mapped[str | None] = mapped_column(Text)
    purchase_order_id: Mapped[int | None] = mapped_column(ForeignKey("purchase_orders.id"))
    alert_id: Mapped[int | None] = mapped_column(ForeignKey("alerts.id"))  # the alert it was made from, if any
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(default=utcnow, onupdate=utcnow)
    version: Mapped[int] = mapped_column(default=1)

    location: Mapped["Location"] = relationship(lazy="joined")  # noqa: F821
    resource: Mapped["Resource"] = relationship(lazy="joined")  # noqa: F821
    requested_by: Mapped["User | None"] = relationship(foreign_keys=[requested_by_user_id], lazy="joined")  # noqa: F821
    reviewed_by: Mapped["User | None"] = relationship(foreign_keys=[reviewed_by_user_id], lazy="joined")  # noqa: F821

    __mapper_args__ = {"version_id_col": version}
