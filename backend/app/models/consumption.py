from datetime import date, datetime

from sqlalchemy import CheckConstraint, ForeignKey, Index
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base, utcnow
from app.models.enums import ConsumptionSource, db_enum


class ConsumptionRecord(Base):
    """Real consumption (used as ML history). Transfers never create rows here."""

    __tablename__ = "consumption_records"
    __table_args__ = (
        CheckConstraint("quantity > 0", name="quantity_positive"),
        Index("ix_consumption_records_resource_location_date", "resource_id", "location_id", "date"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    resource_id: Mapped[int] = mapped_column(ForeignKey("resources.id"))
    location_id: Mapped[int] = mapped_column(ForeignKey("locations.id"))
    date: Mapped[date]
    quantity: Mapped[int]
    source: Mapped[ConsumptionSource] = mapped_column(db_enum(ConsumptionSource, "consumption_source"))
    stock_movement_id: Mapped[int | None] = mapped_column(ForeignKey("stock_movements.id"), unique=True)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
