from fastapi import APIRouter, Depends, Query, status

from app.api.auth import CurrentUser, require_admin
from app.api.deps import DB
from app.models.enums import PurchaseRequestStatus
from app.schemas.requests import (
    OrderRequestTemplate, PurchaseRequestApprove, PurchaseRequestCancel, PurchaseRequestCreate, PurchaseRequestRead,
    PurchaseRequestReject,
)
from app.services import request_service

router = APIRouter(prefix="/order-requests", tags=["order requests"])


@router.get("", response_model=list[PurchaseRequestRead])
def list_requests(db: DB, user: CurrentUser, status_: PurchaseRequestStatus | None = Query(None, alias="status"), location_id: int | None = None):
    """Admin: all requests (filter by location). Local user: requests of their location. Waiting ones first."""
    return request_service.list_requests(db, user, status=status_, location_id=location_id)


@router.post("", response_model=PurchaseRequestRead, status_code=status.HTTP_201_CREATED)
def create_request(data: PurchaseRequestCreate, db: DB, user: CurrentUser):
    """Ask an admin to order something. Admins are notified."""
    return request_service.create(db, user, data)


@router.get("/template", response_model=OrderRequestTemplate)
def request_template(alert_id: int, db: DB, user: CurrentUser):
    """A prefilled order request for an alert at the user's location (resource, suggested quantity, note).
    `existing_request_id` is set when a request for that resource there is already waiting."""
    return request_service.template(db, user, alert_id)


@router.get("/{request_id}", response_model=PurchaseRequestRead)
def get_request(request_id: int, db: DB, user: CurrentUser):
    return request_service.get(db, user, request_id)


@router.post("/{request_id}/cancel", response_model=PurchaseRequestRead)
def cancel_request(request_id: int, data: PurchaseRequestCancel, db: DB, user: CurrentUser):
    """The requester withdraws their request while it is still waiting."""
    return request_service.cancel(db, user, request_id, data)


@router.post("/{request_id}/approve", response_model=PurchaseRequestRead, dependencies=[Depends(require_admin)])
def approve_request(request_id: int, data: PurchaseRequestApprove, db: DB, user: CurrentUser):
    """Admin: creates a purchase order and an expected delivery to the requesting location, in one transaction.
    As with accepting a recommendation, approving means the order was actually placed with the supplier."""
    return request_service.approve(db, user, request_id, data)


@router.post("/{request_id}/reject", response_model=PurchaseRequestRead, dependencies=[Depends(require_admin)])
def reject_request(request_id: int, data: PurchaseRequestReject, db: DB, user: CurrentUser):
    """Admin: reject with a reason; the requester is notified."""
    return request_service.reject(db, user, request_id, data)
