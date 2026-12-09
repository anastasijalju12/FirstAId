from fastapi import APIRouter, Depends, status

from app.api.auth import CurrentUser, require_admin, require_own_location
from app.api.deps import DB
from app.schemas.locations import LocationCreate, LocationRead, OrganizationRead
from app.services import resource_service

router = APIRouter(tags=["locations"])


@router.get("/locations", response_model=list[LocationRead])
def list_locations(db: DB, user: CurrentUser, organization_id: int | None = None):
    """Local users see only their own location."""
    items = resource_service.list_locations(db, organization_id=organization_id)
    return items if user.is_admin else [loc for loc in items if loc.id == user.location_id]


@router.post("/locations", response_model=LocationRead, status_code=status.HTTP_201_CREATED,
             dependencies=[Depends(require_admin)])
def create_location(data: LocationCreate, db: DB):
    return resource_service.create_location(db, data)


@router.get("/locations/{location_id}", response_model=LocationRead)
def get_location(location_id: int, db: DB, user: CurrentUser):
    require_own_location(user, location_id, f"Location {location_id}")
    return resource_service.location(db, location_id)


@router.get("/organizations", response_model=list[OrganizationRead])
def list_organizations(db: DB):
    return resource_service.list_organizations(db)
