"""Who is calling, and what may they see.

Every /api/v1 route except /auth/login requires a valid session cookie. `require_admin` guards admin-only routers.
For a LOCAL_USER, `scope_location` pins every location filter to their own location: asking for another location
gives 404 exactly like a location that does not exist, so other locations are not revealed."""

from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, Request

from app.core.context import current_user_id
from app.core.database import get_sessionmaker
from app.core.errors import AuthenticationError, NotFoundError, PermissionDeniedError
from app.core.security import COOKIE_NAME, decode_session_token
from app.models.enums import UserRole
from app.services import user_service


@dataclass(frozen=True)
class Principal:
    id: int
    email: str
    full_name: str
    role: UserRole
    location_id: int | None
    location_name: str | None

    @property
    def is_admin(self) -> bool:
        return self.role == UserRole.ADMIN


async def require_user(request: Request) -> Principal:
    """Async on purpose: it runs in the request's own context, so the contextvar it sets is seen by the endpoint
    and the services it calls (also when they run in the thread pool)."""
    token = request.cookies.get(COOKIE_NAME)
    decoded = decode_session_token(token) if token else None
    if decoded is None:
        raise AuthenticationError("Not logged in or the session has expired")
    with get_sessionmaker()() as db:
        user = user_service.active_user(db, *decoded)
        if user is None:
            raise AuthenticationError("Not logged in or the session has expired")
        principal = Principal(
            id=user.id, email=user.email, full_name=user.full_name, role=user.role,
            location_id=user.location_id, location_name=user.location.name if user.location else None,
        )
    current_user_id.set(principal.id)
    request.state.user = principal
    return principal


async def require_admin(user: Annotated[Principal, Depends(require_user)]) -> Principal:
    if not user.is_admin:
        raise PermissionDeniedError("Only an admin can do this")
    return user


CurrentUser = Annotated[Principal, Depends(require_user)]
AdminUser = Annotated[Principal, Depends(require_admin)]


def scope_location(user: Principal, location_id: int | None) -> int | None:
    """Admin: the requested filter (None = all). Local user: always their own location."""
    if user.is_admin:
        return location_id
    if location_id is not None and location_id != user.location_id:
        raise NotFoundError(f"Location {location_id} not found")
    return user.location_id


def require_own_location(user: Principal, location_id: int | None, what: str = "Location") -> None:
    """For a single record: a local user may only touch records of their own location (404 otherwise)."""
    if not user.is_admin and location_id != user.location_id:
        raise NotFoundError(f"{what} not found")
