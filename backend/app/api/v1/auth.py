from fastapi import APIRouter, Response

from app.api.auth import CurrentUser
from app.api.deps import DB
from app.core.config import get_settings
from app.core.security import COOKIE_NAME, create_session_token
from app.schemas.users import LoginRequest, Me
from app.services import user_service

router = APIRouter(prefix="/auth", tags=["auth"])


def _me(u) -> Me:
    return Me(id=u.id, email=u.email, full_name=u.full_name, role=u.role, location_id=u.location_id,
              location_name=u.location.name if getattr(u, "location", None) else getattr(u, "location_name", None))


@router.post("/login", response_model=Me)
def login(data: LoginRequest, response: Response, db: DB):
    """Sets the session cookie (httpOnly, SameSite=Strict). Repeated failures for one email are slowed down (429)."""
    user = user_service.authenticate(db, data.email, data.password)
    token, max_age = create_session_token(user.id, user.session_version)
    response.set_cookie(
        COOKIE_NAME, token, max_age=max_age, httponly=True, samesite="strict",
        secure=get_settings().cookie_secure, path="/",
    )
    return _me(user)


@router.post("/logout", status_code=204)
def logout(response: Response):
    """Clears the session cookie (works even when the session has already expired)."""
    response.delete_cookie(COOKIE_NAME, path="/", httponly=True, samesite="strict", secure=get_settings().cookie_secure)


@router.get("/me", response_model=Me)
def me(user: CurrentUser):
    return Me(id=user.id, email=user.email, full_name=user.full_name, role=user.role,
              location_id=user.location_id, location_name=user.location_name)
