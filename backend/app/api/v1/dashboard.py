from fastapi import APIRouter

from app.api.deps import DB
from app.schemas.dashboard import AttentionCounts, DashboardSummary
from app.services import dashboard_service

router = APIRouter(prefix="/dashboard", tags=["dashboard"])


@router.get("/summary", response_model=DashboardSummary)
def dashboard_summary(db: DB):
    return dashboard_service.summary(db)


@router.get("/attention", response_model=AttentionCounts)
def attention(db: DB):
    """Counts of open alerts and recommendations waiting for a decision (for the navigation badge)."""
    return dashboard_service.attention(db)
