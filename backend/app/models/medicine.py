from sqlalchemy import ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base


class Medicine(Base):
    __tablename__ = "medicines"

    resource_id: Mapped[int] = mapped_column(ForeignKey("resources.id", ondelete="CASCADE"), primary_key=True)
    active_ingredient: Mapped[str] = mapped_column(String(200))
    strength: Mapped[str] = mapped_column(String(64))
    pharmaceutical_form: Mapped[str] = mapped_column(String(64))
    atc_code: Mapped[str | None] = mapped_column(String(16), index=True)

    resource: Mapped["Resource"] = relationship(back_populates="medicine")  # noqa: F821
