from fastapi import APIRouter, Response, status

from app.api.deps import DB, Limit, Offset, set_total
from app.models.enums import ResourceCategory
from app.schemas.resources import ResourceCreate, ResourceRead, ResourceUpdate
from app.services import resource_service
from app.services.lookup import get_resource

router = APIRouter(prefix="/resources", tags=["resources"])


@router.get("", response_model=list[ResourceRead])
def list_resources(
    db: DB,
    response: Response,
    category: ResourceCategory | None = None,
    name: str | None = None,
    is_active: bool | None = None,
    limit: Limit = 100,
    offset: Offset = 0,
):
    items, total = resource_service.list_resources(
        db, category=category, name=name, is_active=is_active, limit=limit, offset=offset
    )
    set_total(response, total)
    return items


@router.post("", response_model=ResourceRead, status_code=status.HTTP_201_CREATED)
def create_resource(data: ResourceCreate, db: DB):
    return resource_service.create_resource(db, data)


@router.get("/{resource_id}", response_model=ResourceRead)
def get_resource_detail(resource_id: int, db: DB):
    return get_resource(db, resource_id)


@router.put("/{resource_id}", response_model=ResourceRead)
def update_resource(resource_id: int, data: ResourceUpdate, db: DB):
    return resource_service.update_resource(db, resource_id, data)


@router.delete("/{resource_id}", response_model=ResourceRead)
def deactivate_resource(resource_id: int, db: DB):
    """Soft delete: sets is_active=false. Stock and history are kept."""
    return resource_service.deactivate_resource(db, resource_id)


@router.post("/{resource_id}/activate", response_model=ResourceRead)
def activate_resource(resource_id: int, db: DB):
    """Undo a deactivation: the resource is usable in forms and planning again."""
    return resource_service.activate_resource(db, resource_id)
