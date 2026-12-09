from fastapi import APIRouter, status

from app.api.deps import DB
from app.schemas.locations import LocationCreate, LocationRead, OrganizationRead
from app.services import resource_service

router = APIRouter(tags=["locations"])


@router.get("/locations", response_model=list[LocationRead])
def list_locations(db: DB, organization_id: int | None = None):
    return resource_service.list_locations(db, organization_id=organization_id)


@router.post("/locations", response_model=LocationRead, status_code=status.HTTP_201_CREATED)
def create_location(data: LocationCreate, db: DB):
    return resource_service.create_location(db, data)


@router.get("/locations/{location_id}", response_model=LocationRead)
def get_location(location_id: int, db: DB):
    return resource_service.location(db, location_id)


@router.get("/organizations", response_model=list[OrganizationRead])
def list_organizations(db: DB):
    return resource_service.list_organizations(db)
