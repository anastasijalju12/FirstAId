from datetime import datetime

from sqlalchemy import CheckConstraint, ForeignKey, Index, Text, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.context import acting_user_id
from app.core.database import Base, utcnow
from app.models.enums import Criticality, LeadTimeSource, db_enum


class PlanningPolicy(Base):
    """Planning parameters for a resource, set by the institution (ML contract v2 `planning_policy`).

    location_id NULL is the resource-wide default; a row with a location overrides it field by field
    (a NULL field inherits the default). Nothing is invented: a field unknown at both levels stays unknown.
    """

    __tablename__ = "planning_policies"
    __table_args__ = (
        CheckConstraint("minimum_required_stock IS NULL OR minimum_required_stock >= 0", name="min_stock_non_negative"),
        CheckConstraint("coverage_days IS NULL OR coverage_days BETWEEN 1 AND 30", name="coverage_days_range"),
        CheckConstraint("lead_time_days IS NULL OR lead_time_days BETWEEN 1 AND 30", name="lead_time_days_range"),
        CheckConstraint("(lead_time_days IS NULL) = (lead_time_source IS NULL)", name="lead_time_source_with_value"),
        Index("uq_planning_policies_default", "resource_id", unique=True,
              postgresql_where=text("location_id IS NULL")),
        Index("uq_planning_policies_location", "resource_id", "location_id", unique=True,
              postgresql_where=text("location_id IS NOT NULL")),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    # Optimistic locking: every UPDATE checks and bumps it; a client sending an older value gets 409.
    version: Mapped[int] = mapped_column(default=1, server_default="1")
    __mapper_args__ = {"version_id_col": version}
    resource_id: Mapped[int] = mapped_column(ForeignKey("resources.id"), index=True)
    location_id: Mapped[int | None] = mapped_column(ForeignKey("locations.id"))
    criticality: Mapped[Criticality | None] = mapped_column(db_enum(Criticality, "criticality"))
    minimum_required_stock: Mapped[int | None]
    coverage_days: Mapped[int | None]
    lead_time_days: Mapped[int | None]
    lead_time_source: Mapped[LeadTimeSource | None] = mapped_column(db_enum(LeadTimeSource, "lead_time_source"))
    # True for values generated with the synthetic demo data, so they are never mistaken for an institution's policy.
    is_synthetic: Mapped[bool] = mapped_column(default=False, server_default="false")
    note: Mapped[str | None] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(default=utcnow, onupdate=utcnow)
    updated_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id"), default=acting_user_id, onupdate=acting_user_id
    )

    resource: Mapped["Resource"] = relationship(lazy="joined")  # noqa: F821
    location: Mapped["Location | None"] = relationship(lazy="joined")  # noqa: F821
    updated_by: Mapped["User | None"] = relationship(lazy="joined")  # noqa: F821
