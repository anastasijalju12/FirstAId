from datetime import datetime

from sqlalchemy import ForeignKey, Index, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base, utcnow
from app.models.enums import AlertSeverity, AlertSource, AlertStatus, AlertType, db_enum


class Alert(Base):
    __tablename__ = "alerts"
    __table_args__ = (
        # At most one unresolved alert per fingerprint (same condition is not raised twice).
        Index(
            "uq_alerts_open_fingerprint",
            "fingerprint",
            unique=True,
            postgresql_where="status <> 'RESOLVED' AND fingerprint IS NOT NULL",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    # Optimistic locking: every UPDATE checks and bumps it; a client sending an older value gets 409.
    version: Mapped[int] = mapped_column(default=1, server_default="1")
    __mapper_args__ = {"version_id_col": version}
    resource_id: Mapped[int | None] = mapped_column(ForeignKey("resources.id"), index=True)
    location_id: Mapped[int | None] = mapped_column(ForeignKey("locations.id"))
    alert_type: Mapped[AlertType] = mapped_column(db_enum(AlertType, "alert_type"), index=True)
    severity: Mapped[AlertSeverity] = mapped_column(db_enum(AlertSeverity, "alert_severity"))
    title: Mapped[str] = mapped_column(String(300))
    description: Mapped[str | None] = mapped_column(Text)
    status: Mapped[AlertStatus] = mapped_column(
        db_enum(AlertStatus, "alert_status"), default=AlertStatus.OPEN, index=True
    )
    source: Mapped[AlertSource] = mapped_column(db_enum(AlertSource, "alert_source"), default=AlertSource.RULE)
    fingerprint: Mapped[str | None] = mapped_column(String(200))
    is_simulated: Mapped[bool] = mapped_column(default=False)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(default=utcnow, onupdate=utcnow)
    resolved_at: Mapped[datetime | None]
    status_changed_by_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))  # None = by the rules
    status_changed_by: Mapped["User | None"] = relationship(  # noqa: F821
        foreign_keys=[status_changed_by_user_id], lazy="joined"
    )

    resource: Mapped["Resource | None"] = relationship(lazy="joined")  # noqa: F821
    location: Mapped["Location | None"] = relationship(lazy="joined")  # noqa: F821
