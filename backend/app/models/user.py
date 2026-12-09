from datetime import datetime

from sqlalchemy import CheckConstraint, ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base, utcnow
from app.models.enums import UserRole, db_enum


class User(Base):
    """A person who logs in. ADMIN sees and does everything; LOCAL_USER works at exactly one location."""

    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint("email = lower(email)", name="email_lowercase"),  # unique case-insensitively
        CheckConstraint(
            "(role = 'ADMIN' AND location_id IS NULL) OR (role = 'LOCAL_USER' AND location_id IS NOT NULL)",
            name="location_matches_role",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(254), unique=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    full_name: Mapped[str] = mapped_column(String(200))
    role: Mapped[UserRole] = mapped_column(db_enum(UserRole, "user_role"))
    location_id: Mapped[int | None] = mapped_column(ForeignKey("locations.id"), index=True)
    is_active: Mapped[bool] = mapped_column(default=True)
    # Bumped on password reset, deactivation and role/location change: older login cookies stop working.
    session_version: Mapped[int] = mapped_column(default=1)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(default=utcnow, onupdate=utcnow)
    last_login_at: Mapped[datetime | None]
    version: Mapped[int] = mapped_column(default=1)

    location: Mapped["Location | None"] = relationship(lazy="joined")  # noqa: F821

    __mapper_args__ = {"version_id_col": version}


class LoginAttempt(Base):
    """Failed logins per email (also for unknown emails), used to slow down password guessing."""

    __tablename__ = "login_attempts"

    email: Mapped[str] = mapped_column(String(254), primary_key=True)
    failed_count: Mapped[int] = mapped_column(default=0)
    last_failed_at: Mapped[datetime | None]
