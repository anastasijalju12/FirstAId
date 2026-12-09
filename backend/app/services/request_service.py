"""Order requests: a location asks, an admin approves (-> purchase order + expected delivery) or rejects.

Every state change locks the request row (SELECT ... FOR UPDATE) and checks status and version inside the same
transaction, so two admins approving at the same moment produce exactly one purchase order."""

from typing import Protocol

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.database import utcnow
from app.core.errors import BusinessValidationError, ConflictError, NotFoundError, PermissionDeniedError, StaleVersionError
from app.models import PurchaseRequest
from app.models.enums import NotificationType, PurchaseRequestStatus
from app.schemas.requests import (
    PurchaseRequestApprove, PurchaseRequestCancel, PurchaseRequestCreate, PurchaseRequestRead, PurchaseRequestReject,
)
from app.services import notification_service, procurement_service
from app.services.lookup import get_location, get_resource


class Actor(Protocol):
    id: int
    location_id: int | None

    @property
    def is_admin(self) -> bool: ...


BOARD_LINK = "/requests"


def _get(db: Session, actor: Actor, request_id: int, *, lock: bool = False) -> PurchaseRequest:
    q = select(PurchaseRequest).where(PurchaseRequest.id == request_id)
    if lock:
        q = q.with_for_update(of=PurchaseRequest)
    r = db.scalars(q).unique().one_or_none()
    # A local user does not see requests of other locations (not even that they exist).
    if r is None or (not actor.is_admin and r.location_id != actor.location_id):
        raise NotFoundError(f"Order request {request_id} not found")
    return r


def _check_open(r: PurchaseRequest, version: int) -> None:
    if r.status != PurchaseRequestStatus.SUBMITTED:
        raise ConflictError(f"Order request #{r.id} is already {r.status.value.lower()}")
    if r.version != version:
        raise StaleVersionError(f"Order request #{r.id} was changed by someone else; reload and try again")


def create(db: Session, actor: Actor, data: PurchaseRequestCreate) -> PurchaseRequestRead:
    if actor.is_admin:
        if data.location_id is None:
            raise BusinessValidationError("location_id is required")
        location_id = data.location_id
    else:
        if data.location_id not in (None, actor.location_id):
            raise NotFoundError(f"Location {data.location_id} not found")
        location_id = actor.location_id
    location = get_location(db, location_id)
    resource = get_resource(db, data.resource_id, require_active=True)
    r = PurchaseRequest(location_id=location.id, resource_id=resource.id, quantity=data.quantity,
                        needed_by=data.needed_by, note=data.note)
    db.add(r)
    db.flush()
    notification_service.notify(
        db, notification_service.admin_ids(db), NotificationType.ORDER_REQUEST,
        f"Order request: {data.quantity} {resource.unit} {resource.name} for {location.name}",
        body=data.note, link=f"{BOARD_LINK}?id={r.id}",
    )
    db.commit()
    return get(db, actor, r.id)


def get(db: Session, actor: Actor, request_id: int) -> PurchaseRequestRead:
    r = _get(db, actor, request_id)
    db.refresh(r)  # relationships (reviewer, requester) set by id in this session
    return PurchaseRequestRead.from_model(r)


def list_requests(db: Session, actor: Actor, *, status: PurchaseRequestStatus | None = None,
                  location_id: int | None = None, limit: int = 200) -> list[PurchaseRequestRead]:
    q = select(PurchaseRequest)
    if not actor.is_admin:
        location_id = actor.location_id
    if location_id is not None:
        q = q.where(PurchaseRequest.location_id == location_id)
    if status is not None:
        q = q.where(PurchaseRequest.status == status)
    # Waiting ones first, then newest.
    q = q.order_by((PurchaseRequest.status != PurchaseRequestStatus.SUBMITTED), PurchaseRequest.created_at.desc(),
                   PurchaseRequest.id.desc()).limit(limit)
    return [PurchaseRequestRead.from_model(r) for r in db.scalars(q).unique().all()]


def cancel(db: Session, actor: Actor, request_id: int, data: PurchaseRequestCancel) -> PurchaseRequestRead:
    r = _get(db, actor, request_id, lock=True)
    if r.requested_by_user_id != actor.id:
        raise PermissionDeniedError("Only the person who sent the request can cancel it")
    _check_open(r, data.version)
    r.status = PurchaseRequestStatus.CANCELLED
    # Same transaction: the admins' "new request" notices no longer need action, and they learn it was withdrawn.
    link = f"{BOARD_LINK}?id={r.id}"
    notification_service.mark_read_by_link(db, NotificationType.ORDER_REQUEST, link)
    who = r.requested_by.full_name if r.requested_by else "the requester"
    notification_service.notify(
        db, notification_service.admin_ids(db), NotificationType.REQUEST_CANCELLED,
        f"Request #{r.id} cancelled by {who}",
        body=f"{r.quantity} {r.resource.unit} {r.resource.name} for {r.location.name}", link=link,
    )
    db.commit()
    return get(db, actor, r.id)


def approve(db: Session, actor: Actor, request_id: int, data: PurchaseRequestApprove) -> PurchaseRequestRead:
    r = _get(db, actor, request_id, lock=True)
    _check_open(r, data.version)
    if procurement_service.current_offer(db, data.supplier_id, r.resource_id) is None:
        raise BusinessValidationError("This supplier has no current offer for the resource; add an offer or choose another supplier")
    quantity = data.quantity or r.quantity
    po = procurement_service._create_purchase_order(  # noqa: SLF001 - same transaction on purpose
        db, supplier_id=data.supplier_id,
        items=[{"resource_id": r.resource_id, "destination_location_id": r.location_id, "quantity": quantity,
                "unit_price": data.unit_price, "expected_date": data.expected_date}],
        note=f"From order request #{r.id}" + (f": {data.review_note}" if data.review_note else ""),
    )
    r.status = PurchaseRequestStatus.APPROVED
    r.reviewed_by_user_id, r.reviewed_at, r.review_note = actor.id, utcnow(), data.review_note
    r.purchase_order_id = po.id
    changed = "" if quantity == r.quantity else f" (quantity changed from {r.quantity} to {quantity})"
    notification_service.notify(
        db, [r.requested_by_user_id] if r.requested_by_user_id else [], NotificationType.REQUEST_APPROVED,
        f"Approved: {r.resource.name} for {r.location.name}{changed}",
        body=f"Purchase order #{po.id} from {po.supplier.name}." + (f" {data.review_note}" if data.review_note else ""),
        link="/deliveries",
    )
    db.commit()
    return get(db, actor, r.id)


def reject(db: Session, actor: Actor, request_id: int, data: PurchaseRequestReject) -> PurchaseRequestRead:
    r = _get(db, actor, request_id, lock=True)
    _check_open(r, data.version)
    r.status = PurchaseRequestStatus.REJECTED
    r.reviewed_by_user_id, r.reviewed_at, r.review_note = actor.id, utcnow(), data.review_note
    notification_service.notify(
        db, [r.requested_by_user_id] if r.requested_by_user_id else [], NotificationType.REQUEST_REJECTED,
        f"Rejected: {r.quantity} {r.resource.unit} {r.resource.name}", body=data.review_note,
        link=f"{BOARD_LINK}?id={r.id}",
    )
    db.commit()
    return get(db, actor, r.id)
