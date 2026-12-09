from fastapi import APIRouter, Query

from app.api.auth import CurrentUser
from app.api.deps import DB
from app.schemas.notifications import NotificationRead, UnreadCount
from app.services import notification_service

router = APIRouter(prefix="/notifications", tags=["notifications"])


@router.get("", response_model=list[NotificationRead])
def list_notifications(db: DB, user: CurrentUser, unread_only: bool = False, limit: int = Query(30, ge=1, le=200)):
    """The signed-in user's notifications, newest first."""
    return notification_service.list_for(db, user.id, unread_only=unread_only, limit=limit)


@router.get("/unread-count", response_model=UnreadCount)
def unread_count(db: DB, user: CurrentUser):
    return UnreadCount(unread=notification_service.unread_count(db, user.id))


@router.post("/{notification_id}/read", response_model=NotificationRead)
def mark_read(notification_id: int, db: DB, user: CurrentUser):
    return notification_service.mark_read(db, user.id, notification_id)


@router.post("/read-all", response_model=UnreadCount)
def mark_all_read(db: DB, user: CurrentUser):
    notification_service.mark_all_read(db, user.id)
    return UnreadCount(unread=0)
