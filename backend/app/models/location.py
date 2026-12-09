from sqlalchemy import ForeignKey, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base
from app.models.enums import LocationType, db_enum


class Location(Base):
    __tablename__ = "locations"
    __table_args__ = (UniqueConstraint("organization_id", "name"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    organization_id: Mapped[int] = mapped_column(ForeignKey("organizations.id"), index=True)
    name: Mapped[str] = mapped_column(String(200))
    location_type: Mapped[LocationType] = mapped_column(db_enum(LocationType, "location_type"))
    address: Mapped[str | None] = mapped_column(String(300))

    organization: Mapped["Organization"] = relationship(back_populates="locations")  # noqa: F821
