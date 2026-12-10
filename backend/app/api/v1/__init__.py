from fastapi import APIRouter, Depends

from app.api.auth import require_admin, require_user
from app.api.v1 import (
    alerts,
    auth,
    dashboard,
    deliveries,
    forecasts,
    inventory,
    locations,
    notifications,
    planning,
    procurement,
    recommendations,
    requests,
    resources,
    suppliers,
    users,
)

api_router = APIRouter(prefix="/api/v1")
api_router.include_router(auth.router)  # login is public; /auth/me and /auth/logout check the cookie themselves

# Admin only: planning, purchasing, prices and user management.
for module in (suppliers, procurement, forecasts, recommendations, planning, users):
    api_router.include_router(module.router, dependencies=[Depends(require_admin)])

# Every logged-in user; local users are limited to their own location inside these routers.
for module in (resources, locations, inventory, deliveries, alerts, dashboard, requests, notifications):
    api_router.include_router(module.router, dependencies=[Depends(require_user)])
