from fastapi import APIRouter, status

from app.api.auth import AdminUser
from app.api.deps import DB
from app.schemas.users import PasswordReset, UserCreate, UserRead, UserUpdate
from app.services import user_service

router = APIRouter(prefix="/users", tags=["users"])


@router.get("", response_model=list[UserRead])
def list_users(db: DB, include_inactive: bool = True):
    return user_service.list_users(db, include_inactive=include_inactive)


@router.post("", response_model=UserRead, status_code=status.HTTP_201_CREATED)
def create_user(data: UserCreate, db: DB):
    return user_service.create_user(db, data)


@router.get("/{user_id}", response_model=UserRead)
def get_user(user_id: int, db: DB):
    return user_service.get_user(db, user_id)


@router.patch("/{user_id}", response_model=UserRead)
def update_user(user_id: int, data: UserUpdate, db: DB, admin: AdminUser):
    """Edit name, role, location or active flag. Send the `version` you read; 409 if someone changed it meanwhile.
    An admin cannot deactivate or demote themselves, and the last active admin cannot be removed."""
    return user_service.update_user(db, user_id, data, acting_user_id=admin.id)


@router.post("/{user_id}/password", response_model=UserRead)
def reset_password(user_id: int, data: PasswordReset, db: DB):
    """Set a new password; the user is signed out everywhere."""
    return user_service.reset_password(db, user_id, data.password)
