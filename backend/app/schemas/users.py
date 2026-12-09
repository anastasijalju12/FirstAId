from datetime import datetime

from pydantic import BaseModel, EmailStr, Field, field_validator

from app.models.enums import UserRole
from app.models.user import User

PASSWORD_MIN = 10


class UserRead(BaseModel):
    id: int
    email: str
    full_name: str
    role: UserRole
    location_id: int | None
    location_name: str | None
    is_active: bool
    created_at: datetime
    last_login_at: datetime | None
    version: int

    @classmethod
    def from_model(cls, u: User) -> "UserRead":
        return cls(
            id=u.id, email=u.email, full_name=u.full_name, role=u.role, location_id=u.location_id,
            location_name=u.location.name if u.location else None, is_active=u.is_active,
            created_at=u.created_at, last_login_at=u.last_login_at, version=u.version,
        )


class _Password(BaseModel):
    password: str = Field(min_length=PASSWORD_MIN, max_length=200)


class UserCreate(_Password):
    email: EmailStr
    full_name: str = Field(min_length=1, max_length=200)
    role: UserRole
    location_id: int | None = None

    @field_validator("email")
    @classmethod
    def _lower(cls, v: str) -> str:
        return v.strip().lower()


class UserUpdate(BaseModel):
    """Admin edit. `version` is the value the client read; a stale one gives 409."""

    version: int
    full_name: str | None = Field(default=None, min_length=1, max_length=200)
    role: UserRole | None = None
    location_id: int | None = None
    is_active: bool | None = None


class PasswordReset(_Password):
    pass


class LoginRequest(BaseModel):
    email: str = Field(min_length=1, max_length=254)
    password: str = Field(min_length=1, max_length=200)


class Me(BaseModel):
    id: int
    email: str
    full_name: str
    role: UserRole
    location_id: int | None
    location_name: str | None
    session_expires_at: datetime | None = None
