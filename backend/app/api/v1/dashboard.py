from fastapi import APIRouter, Depends

from app.api.auth import CurrentUser, require_admin
from app.api.deps import DB
from app.core.errors import NotFoundError
from app.schemas.dashboard import AttentionCounts, DashboardSummary, LocationDashboard
from app.services import dashboard_service

router = APIRouter(prefix="/dashboard", tags=["dashboard"])


@router.get("/summary", response_model=DashboardSummary, dependencies=[Depends(require_admin)])
def dashboard_summary(db: DB):
    """Organization-wide dashboard (admin)."""
    return dashboard_service.summary(db)


@router.get("/location", response_model=LocationDashboard)
def location_dashboard(db: DB, user: CurrentUser, location_id: int | None = None):
    """One location's dashboard: a local user always gets their own; an admin chooses `location_id`."""
    target = user.location_id if not user.is_admin else location_id
    if target is None or (not user.is_admin and location_id not in (None, user.location_id)):
        raise NotFoundError("Location not found")
    return dashboard_service.location_dashboard(db, target)


@router.get("/attention", response_model=AttentionCounts)
def attention(db: DB, user: CurrentUser):
    """Counts for the navigation badge. Admin: open alerts + recommendations waiting for a decision.
    Local user: open alerts of their location."""
    return dashboard_service.attention(db, location_id=None if user.is_admin else user.location_id)
