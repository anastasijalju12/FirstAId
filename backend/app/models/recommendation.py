from datetime import date, datetime

from sqlalchemy import CheckConstraint, ForeignKey, String, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base, utcnow
from app.models.enums import RecommendationStatus, RecommendationType, db_enum


class Recommendation(Base):
    __tablename__ = "recommendations"
    __table_args__ = (
        CheckConstraint("suggested_quantity > 0", name="quantity_positive"),
        CheckConstraint(
            "(recommendation_type = 'PURCHASE' AND source_location_id IS NULL)"
            " OR (recommendation_type = 'TRANSFER' AND supplier_id IS NULL AND source_location_id IS NOT NULL"
            " AND source_location_id <> destination_location_id)",
            name="type_fields_consistent",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    # Optimistic locking: every UPDATE checks and bumps it; a client sending an older value gets 409.
    version: Mapped[int] = mapped_column(default=1, server_default="1")
    __mapper_args__ = {"version_id_col": version}
    resource_id: Mapped[int] = mapped_column(ForeignKey("resources.id"), index=True)
    destination_location_id: Mapped[int] = mapped_column(ForeignKey("locations.id"))
    source_location_id: Mapped[int | None] = mapped_column(ForeignKey("locations.id"))
    supplier_id: Mapped[int | None] = mapped_column(ForeignKey("suppliers.id"))
    recommendation_type: Mapped[RecommendationType] = mapped_column(
        db_enum(RecommendationType, "recommendation_type")
    )
    suggested_quantity: Mapped[int]
    safety_stock: Mapped[int | None]
    order_by: Mapped[date | None]
    reason: Mapped[str | None] = mapped_column(Text)
    expected_impact: Mapped[dict | None] = mapped_column(JSONB)
    status: Mapped[RecommendationStatus] = mapped_column(
        db_enum(RecommendationStatus, "recommendation_status"), default=RecommendationStatus.PENDING, index=True
    )
    # Values originally proposed by the ML component, kept when a user modifies the recommendation.
    original_values: Mapped[dict | None] = mapped_column(JSONB)
    decision_note: Mapped[str | None] = mapped_column(Text)
    decided_by_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))  # last modify/accept/reject
    decided_by: Mapped["User | None"] = relationship(foreign_keys=[decided_by_user_id], lazy="joined")  # noqa: F821
    model_name: Mapped[str] = mapped_column(String(100))
    model_version: Mapped[str] = mapped_column(String(50))
    is_simulated: Mapped[bool]
    request_id: Mapped[str] = mapped_column(String(64), index=True)
    generated_at: Mapped[datetime]
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(default=utcnow, onupdate=utcnow)
    # Set when another action of the same plan (same request_id) was rejected or superseded: this quantity assumed
    # the whole plan, so it must be reviewed or recomputed (agreed with the ML side, 10.12.2026).
    plan_warning: Mapped[str | None] = mapped_column(Text)

    resource: Mapped["Resource"] = relationship(lazy="joined")  # noqa: F821
    destination_location: Mapped["Location"] = relationship(  # noqa: F821
        foreign_keys=[destination_location_id], lazy="joined"
    )
    source_location: Mapped["Location | None"] = relationship(  # noqa: F821
        foreign_keys=[source_location_id], lazy="joined"
    )
    supplier: Mapped["Supplier | None"] = relationship(lazy="joined")  # noqa: F821


class OptimizationRun(Base):
    """One ML optimization call for a resource at a destination: plan-level warnings, risks and skipped donors.
    Kept also when the plan has no recommendation (no action needed, or no feasible action)."""

    __tablename__ = "optimization_runs"

    id: Mapped[int] = mapped_column(primary_key=True)
    request_id: Mapped[str] = mapped_column(String(64), unique=True)
    schema_version: Mapped[str] = mapped_column(String(8))
    resource_id: Mapped[int] = mapped_column(ForeignKey("resources.id"))
    location_id: Mapped[int] = mapped_column(ForeignKey("locations.id"))
    as_of_date: Mapped[date]
    forecast_request_id: Mapped[str | None] = mapped_column(String(64))
    recommendation_count: Mapped[int]
    alert_count: Mapped[int]
    warnings: Mapped[list | None] = mapped_column(JSONB)
    response_metadata: Mapped[dict | None] = mapped_column(JSONB)
    model_name: Mapped[str] = mapped_column(String(100))
    model_version: Mapped[str] = mapped_column(String(50))
    is_simulated: Mapped[bool]
    generated_at: Mapped[datetime]
    created_at: Mapped[datetime] = mapped_column(default=utcnow, index=True)
