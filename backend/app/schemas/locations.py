from datetime import datetime

from pydantic import BaseModel, Field

from app.models.enums import LocationType
from app.schemas.common import ORMModel


class LocationCreate(BaseModel):
    organization_id: int
    name: str = Field(min_length=1, max_length=200)
    location_type: LocationType
    address: str | None = Field(default=None, max_length=300)


class LocationRead(ORMModel):
    id: int
    organization_id: int
    name: str
    location_type: LocationType
    address: str | None


class OrganizationRead(ORMModel):
    id: int
    name: str
    organization_type: str
    address: str | None
    created_at: datetime
