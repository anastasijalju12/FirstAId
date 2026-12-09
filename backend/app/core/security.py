"""Password hashing (Argon2 via pwdlib) and the signed session token (JWT, HS256)."""

import logging
import secrets
from datetime import datetime, timedelta, timezone
from functools import lru_cache

import jwt
from pwdlib import PasswordHash

from app.core.config import get_settings

log = logging.getLogger(__name__)

COOKIE_NAME = "firstaid_session"
_hasher = PasswordHash.recommended()
# Verified against when the email is unknown, so a wrong email takes as long as a wrong password.
_DUMMY_HASH = _hasher.hash(secrets.token_urlsafe(16))


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password: str, password_hash: str | None) -> bool:
    if password_hash is None:
        _hasher.verify(password, _DUMMY_HASH)
        return False
    return _hasher.verify(password, password_hash)


@lru_cache
def _secret() -> str:
    s = get_settings().jwt_secret
    if s is not None:
        return s.get_secret_value()
    log.warning("JWT_SECRET is not set: using a random secret; logins end when the backend restarts")
    return secrets.token_urlsafe(48)


def create_session_token(user_id: int, session_version: int) -> tuple[str, int]:
    """Returns (token, max_age_seconds)."""
    hours = get_settings().session_hours
    now = datetime.now(timezone.utc)
    payload = {"sub": str(user_id), "sv": session_version, "iat": now, "exp": now + timedelta(hours=hours)}
    return jwt.encode(payload, _secret(), algorithm="HS256"), hours * 3600


def decode_session_token(token: str) -> tuple[int, int] | None:
    """(user_id, session_version), or None if the token is invalid or expired."""
    try:
        payload = jwt.decode(token, _secret(), algorithms=["HS256"], options={"require": ["sub", "exp", "sv"]})
        return int(payload["sub"]), int(payload["sv"])
    except (jwt.PyJWTError, ValueError, KeyError):
        return None
