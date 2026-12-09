"""Users, login and the safeguards around them."""



from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.database import utcnow
from app.core.errors import (
    AuthenticationError,
    BusinessValidationError,
    ConflictError,
    NotFoundError,
    StaleVersionError,
    TooManyAttemptsError,
)
from app.core.security import hash_password, verify_password
from app.models import LoginAttempt, User
from app.models.enums import UserRole
from app.schemas.users import UserCreate, UserRead, UserUpdate
from app.services.lookup import get_location

MAX_WAIT_SECONDS = 15 * 60


def _get(db: Session, user_id: int, *, lock: bool = False) -> User:
    q = select(User).where(User.id == user_id)
    if lock:
        q = q.with_for_update(of=User)
    user = db.scalars(q).one_or_none()
    if user is None:
        raise NotFoundError(f"User {user_id} not found")
    return user


def _check_role_location(db: Session, role: UserRole, location_id: int | None) -> None:
    if role == UserRole.LOCAL_USER:
        if location_id is None:
            raise BusinessValidationError("A local user needs a location")
        get_location(db, location_id)
    elif location_id is not None:
        raise BusinessValidationError("An admin is not tied to a location; leave location empty")


def _active_admins(db: Session) -> int:
    return db.scalar(
        select(func.count(User.id)).where(User.role == UserRole.ADMIN, User.is_active.is_(True))
    ) or 0


def create_user(db: Session, data: UserCreate) -> UserRead:
    _check_role_location(db, data.role, data.location_id)
    if db.scalar(select(User.id).where(User.email == data.email)):
        raise ConflictError(f"A user with email {data.email} already exists")
    user = User(
        email=data.email, full_name=data.full_name.strip(), role=data.role,
        location_id=data.location_id if data.role == UserRole.LOCAL_USER else None,
        password_hash=hash_password(data.password),
    )
    db.add(user)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise ConflictError(f"A user with email {data.email} already exists") from exc
    return UserRead.from_model(user)


def list_users(db: Session, *, include_inactive: bool = True) -> list[UserRead]:
    q = select(User).order_by(User.is_active.desc(), User.role, User.full_name)
    if not include_inactive:
        q = q.where(User.is_active.is_(True))
    return [UserRead.from_model(u) for u in db.scalars(q).all()]


def get_user(db: Session, user_id: int) -> UserRead:
    return UserRead.from_model(_get(db, user_id))


def update_user(db: Session, user_id: int, data: UserUpdate, *, acting_user_id: int) -> UserRead:
    user = _get(db, user_id, lock=True)
    if data.version != user.version:
        raise StaleVersionError("This user was changed by someone else; reload and try again")
    fields = data.model_fields_set - {"version"}
    role = data.role if "role" in fields and data.role else user.role
    location_id = data.location_id if "location_id" in fields else user.location_id
    if role == UserRole.ADMIN:
        location_id = None
    is_active = data.is_active if "is_active" in fields and data.is_active is not None else user.is_active
    _check_role_location(db, role, location_id)

    losing_admin = user.role == UserRole.ADMIN and user.is_active and (role != UserRole.ADMIN or not is_active)
    if losing_admin and user.id == acting_user_id:
        raise ConflictError("You cannot deactivate yourself or remove your own admin role")
    if losing_admin:
        # Lock the admins so two admins cannot demote each other at the same time and leave none.
        db.execute(select(User.id).where(User.role == UserRole.ADMIN, User.is_active.is_(True)).with_for_update())
        if _active_admins(db) <= 1:
            raise ConflictError("This is the last active admin; create or activate another admin first")

    access_changed = (role, location_id, is_active) != (user.role, user.location_id, user.is_active)
    if "full_name" in fields and data.full_name:
        user.full_name = data.full_name.strip()
    user.role, user.location_id, user.is_active = role, location_id, is_active
    if access_changed:
        user.session_version += 1  # signs the user out everywhere
    db.commit()
    return UserRead.from_model(user)


def reset_password(db: Session, user_id: int, password: str) -> UserRead:
    user = _get(db, user_id, lock=True)
    user.password_hash = hash_password(password)
    user.session_version += 1
    db.commit()
    return UserRead.from_model(user)


# --------------------------------------------------------------------- login


def _wait_seconds(failed: int) -> int:
    free = get_settings().login_free_attempts
    if failed < free:
        return 0
    return min(MAX_WAIT_SECONDS, 2 ** (failed - free + 1))  # 2 s, 4 s, 8 s ... 15 min


def authenticate(db: Session, email: str, password: str) -> User:
    email = email.strip().lower()
    now = utcnow()
    attempt = db.scalars(select(LoginAttempt).where(LoginAttempt.email == email).with_for_update()).one_or_none()
    if attempt is not None and attempt.last_failed_at is not None:
        wait = _wait_seconds(attempt.failed_count) - int((now - attempt.last_failed_at).total_seconds())
        if wait > 0:
            db.rollback()
            raise TooManyAttemptsError(f"Too many failed logins for this email; try again in {wait} s", wait)
    user = db.scalars(select(User).where(User.email == email)).one_or_none()
    ok = verify_password(password, user.password_hash if user else None)
    if not ok or user is None or not user.is_active:
        if attempt is None:
            attempt = LoginAttempt(email=email, failed_count=0)
            db.add(attempt)
        attempt.failed_count += 1
        attempt.last_failed_at = now
        try:
            db.commit()
        except IntegrityError:  # two first failures at once: the other one recorded it
            db.rollback()
        # Same message for unknown email, wrong password and inactive user.
        raise AuthenticationError("Wrong email or password")
    if attempt is not None:
        db.delete(attempt)
    user.last_login_at = now
    db.commit()
    return user


def failed_login_count(db: Session, email: str) -> int:
    a = db.get(LoginAttempt, email.strip().lower())
    return a.failed_count if a else 0


def active_user(db: Session, user_id: int, session_version: int) -> User | None:
    user = db.get(User, user_id)
    if user is None or not user.is_active or user.session_version != session_version:
        return None
    return user


def ensure_created_admin(db: Session, email: str, full_name: str, password: str) -> UserRead:
    """For the CLI: create an admin (fails if the email exists)."""
    return create_user(db, UserCreate(email=email, full_name=full_name, role=UserRole.ADMIN, password=password))


