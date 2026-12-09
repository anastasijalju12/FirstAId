from fastapi import APIRouter

from app.api.v1 import (
    alerts,
    dashboard,
    deliveries,
    forecasts,
    inventory,
    locations,
    procurement,
    recommendations,
    resources,
    suppliers,
)

api_router = APIRouter(prefix="/api/v1")
for module in (
    resources,
    locations,
    inventory,
    suppliers,
    deliveries,
    procurement,
    forecasts,
    alerts,
    recommendations,
    dashboard,
):
    api_router.include_router(module.router)
