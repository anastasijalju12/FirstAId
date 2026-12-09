from fastapi import APIRouter

from app.api.deps import DB
from app.schemas.dashboard import DashboardSummary
from app.services import dashboard_service

router = APIRouter(prefix="/dashboard", tags=["dashboard"])


@router.get("/summary", response_model=DashboardSummary)
def dashboard_summary(db: DB):
    return dashboard_service.summary(db)
