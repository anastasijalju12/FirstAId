from datetime import datetime

from sqlalchemy import String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base, utcnow
from app.models.enums import ResourceCategory, db_enum


class Resource(Base):
    """Shared catalog row. Category-specific attributes live in their own tables
    (medicines, medical_equipment); a new category adds one table + one enum value."""

    __tablename__ = "resources"

    id: Mapped[int] = mapped_column(primary_key=True)
    # Optimistic locking: every UPDATE checks and bumps it; a client sending an older value gets 409.
    version: Mapped[int] = mapped_column(default=1, server_default="1")
    __mapper_args__ = {"version_id_col": version}
    name: Mapped[str] = mapped_column(String(200), index=True)
    code: Mapped[str] = mapped_column(String(64), unique=True)
    category: Mapped[ResourceCategory] = mapped_column(db_enum(ResourceCategory, "resource_category"), index=True)
    unit: Mapped[str] = mapped_column(String(32))
    description: Mapped[str | None] = mapped_column(Text)
    is_active: Mapped[bool] = mapped_column(default=True)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(default=utcnow, onupdate=utcnow)

    medicine: Mapped["Medicine | None"] = relationship(  # noqa: F821
        back_populates="resource", uselist=False, cascade="all, delete-orphan", lazy="selectin"
    )
    medical_equipment: Mapped["MedicalEquipment | None"] = relationship(  # noqa: F821
        back_populates="resource", uselist=False, cascade="all, delete-orphan", lazy="selectin"
    )

    @property
    def category_code(self) -> str | None:
        """Demand-category code used for forecasting (ATC code for medicines)."""
        if self.medicine is not None:
            return self.medicine.atc_code
        return None
