from sqlalchemy import ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base
from app.models.enums import EquipmentStatus, db_enum


class MedicalEquipment(Base):
    """Model-level catalog item (e.g. "Infusion pump X-200"), stocked by quantity without batches.
    Tracking of individual serial-numbered devices is a later extension."""

    __tablename__ = "medical_equipment"

    resource_id: Mapped[int] = mapped_column(ForeignKey("resources.id", ondelete="CASCADE"), primary_key=True)
    manufacturer: Mapped[str] = mapped_column(String(200))
    model: Mapped[str] = mapped_column(String(200))
    serial_number: Mapped[str | None] = mapped_column(String(100))
    capacity: Mapped[str | None] = mapped_column(String(100))
    equipment_status: Mapped[EquipmentStatus] = mapped_column(
        db_enum(EquipmentStatus, "equipment_status"), default=EquipmentStatus.OPERATIONAL
    )

    resource: Mapped["Resource"] = relationship(back_populates="medical_equipment")  # noqa: F821
