from fastapi import APIRouter, Query, status

from app.api.deps import DB, ML, Limit, Offset
from app.schemas.forecasts import ForecastGenerateRequest, ForecastGenerateResult, ForecastRead, ResourceForecastView
from app.services import forecast_service

router = APIRouter(prefix="/forecasts", tags=["forecasts"])


@router.get("", response_model=list[ForecastRead])
def list_forecasts(
    db: DB,
    resource_id: int | None = None,
    location_id: int | None = None,
    category_code: str | None = None,
    limit: Limit = 200,
    offset: Offset = 0,
):
    return forecast_service.list_forecasts(
        db, resource_id=resource_id, location_id=location_id, category_code=category_code, limit=limit, offset=offset
    )


@router.post("/generate", response_model=ForecastGenerateResult, status_code=status.HTTP_201_CREATED)
async def generate_forecast(data: ForecastGenerateRequest, db: DB, ml: ML):
    """Backend builds the consumption history, calls the ML component, validates and stores the result."""
    return await forecast_service.generate_forecast(db, ml, data)


@router.get("/{resource_id}", response_model=ResourceForecastView)
def resource_forecast(
    resource_id: int,
    db: DB,
    location_id: int | None = Query(default=None, description="Omit for all locations aggregated"),
    history_days: int = Query(default=90, ge=7, le=730),
):
    """Consumption history plus the latest stored forecast run for a resource (and location)."""
    return forecast_service.resource_view(db, resource_id, location_id, history_days)
