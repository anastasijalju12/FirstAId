"""Notifications: written in the caller's transaction (no commit here), so an event and its notifications are
stored together or not at all."""

from collections.abc import Iterable

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.core.context import acting_user_id
from app.core.database import utcnow
from app.core.errors import NotFoundError
from app.models import Alert, Notification, User
from app.models.enums import NotificationType, UserRole
from app.schemas.notifications import NotificationRead


def admin_ids(db: Session) -> list[int]:
    return list(db.scalars(select(User.id).where(User.role == UserRole.ADMIN, User.is_active.is_(True))).all())


def location_user_ids(db: Session, location_id: int | None) -> list[int]:
    if location_id is None:
        return []
    return list(db.scalars(
        select(User.id).where(User.role == UserRole.LOCAL_USER, User.location_id == location_id, User.is_active.is_(True))
    ).all())


def notify(db: Session, user_ids: Iterable[int], type_: NotificationType, title: str, *,
           body: str | None = None, link: str | None = None, skip_actor: bool = True) -> int:
    """Add one notification per recipient. The person who caused the event is not notified about it."""
    actor = acting_user_id() if skip_actor else None
    recipients = sorted({uid for uid in user_ids if uid != actor})
    for uid in recipients:
        db.add(Notification(user_id=uid, type=type_, title=title[:200], body=body, link=link))
    return len(recipients)


def on_new_alert(db: Session, alert: Alert) -> None:
    """A new alert: admins and the users of that location."""
    where = f" at {alert.location.name}" if alert.location_id and alert.location is not None else ""
    notify(
        db, [*admin_ids(db), *location_user_ids(db, alert.location_id)], NotificationType.NEW_ALERT,
        f"{alert.severity.value.title()} alert: {alert.title}", body=f"{alert.description or ''}{where}".strip() or None,
        link=f"/alerts?tab=alerts&id={alert.id}", skip_actor=False,
    )


def mark_read_by_link(db: Session, type_: NotificationType, link: str) -> int:
    """Mark everyone's unread notifications of this type and link as read (the item no longer needs action). No commit."""
    result = db.execute(
        update(Notification)
        .where(Notification.type == type_, Notification.link == link, Notification.read_at.is_(None))
        .values(read_at=utcnow())
    )
    return result.rowcount or 0


def list_for(db: Session, user_id: int, *, unread_only: bool = False, limit: int = 30) -> list[NotificationRead]:
    q = select(Notification).where(Notification.user_id == user_id)
    if unread_only:
        q = q.where(Notification.read_at.is_(None))
    rows = db.scalars(q.order_by(Notification.created_at.desc(), Notification.id.desc()).limit(limit)).all()
    return [NotificationRead.model_validate(n) for n in rows]


def unread_count(db: Session, user_id: int) -> int:
    return db.scalar(
        select(func.count(Notification.id)).where(Notification.user_id == user_id, Notification.read_at.is_(None))
    ) or 0


def mark_read(db: Session, user_id: int, notification_id: int) -> NotificationRead:
    n = db.get(Notification, notification_id)
    if n is None or n.user_id != user_id:  # someone else's notification does not exist for this user
        raise NotFoundError(f"Notification {notification_id} not found")
    if n.read_at is None:
        n.read_at = utcnow()
        db.commit()
    return NotificationRead.model_validate(n)


def mark_all_read(db: Session, user_id: int) -> int:
    result = db.execute(
        update(Notification).where(Notification.user_id == user_id, Notification.read_at.is_(None)).values(read_at=utcnow())
    )
    db.commit()
    return result.rowcount or 0
