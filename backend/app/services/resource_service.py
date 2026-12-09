"""Resource catalog (shared table + category-specific detail tables) and locations."""

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.errors import BusinessValidationError, ConflictError, NotFoundError
from app.models import Location, MedicalEquipment, Medicine, Organization, Resource
from app.models.enums import ResourceCategory
from app.schemas.locations import LocationCreate
from app.schemas.resources import ResourceCreate, ResourceUpdate
from app.services.lookup import get_location, get_resource, check_version


def _commit_or_conflict(db: Session, message: str) -> None:
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise ConflictError(message) from exc


def create_resource(db: Session, data: ResourceCreate) -> Resource:
    if db.scalar(select(Resource.id).where(Resource.code == data.code)):
        raise ConflictError(f"Resource code '{data.code}' already exists")
    resource = Resource(
        name=data.name,
        code=data.code,
        category=data.category,
        unit=data.unit,
        description=data.description,
        is_active=data.is_active,
    )
    if data.category == ResourceCategory.MEDICINE:
        resource.medicine = Medicine(**data.medicine.model_dump())
    elif data.category == ResourceCategory.MEDICAL_EQUIPMENT:
        resource.medical_equipment = MedicalEquipment(**data.medical_equipment.model_dump())
    db.add(resource)
    _commit_or_conflict(db, f"Resource code '{data.code}' already exists")
    db.refresh(resource)
    return resource


def update_resource(db: Session, resource_id: int, data: ResourceUpdate) -> Resource:
    resource = get_resource(db, resource_id)
    check_version(resource, data.version, f"Resource '{resource.name}'")
    changes = data.model_dump(exclude_unset=True, exclude={"medicine", "medical_equipment", "version"})
    if "code" in changes and changes["code"] != resource.code:
        if db.scalar(select(Resource.id).where(Resource.code == changes["code"])):
            raise ConflictError(f"Resource code '{changes['code']}' already exists")
    for key, value in changes.items():
        if value is None and key in ("name", "code", "unit", "is_active"):
            raise BusinessValidationError(f"'{key}' cannot be null")
        setattr(resource, key, value)

    if data.medicine is not None:
        if resource.category != ResourceCategory.MEDICINE:
            raise BusinessValidationError("'medicine' details only apply to MEDICINE resources")
        for key, value in data.medicine.model_dump().items():
            setattr(resource.medicine, key, value)
    if data.medical_equipment is not None:
        if resource.category != ResourceCategory.MEDICAL_EQUIPMENT:
            raise BusinessValidationError("'medical_equipment' details only apply to MEDICAL_EQUIPMENT resources")
        for key, value in data.medical_equipment.model_dump().items():
            setattr(resource.medical_equipment, key, value)
    _commit_or_conflict(db, "Resource update conflicts with an existing resource")
    db.refresh(resource)
    return resource


def deactivate_resource(db: Session, resource_id: int) -> Resource:
    """Soft delete: history, stock and references stay intact."""
    resource = get_resource(db, resource_id)
    resource.is_active = False
    db.commit()
    db.refresh(resource)
    return resource


def activate_resource(db: Session, resource_id: int) -> Resource:
    resource = get_resource(db, resource_id)
    resource.is_active = True
    db.commit()
    db.refresh(resource)
    return resource


def list_resources(
    db: Session,
    *,
    category: ResourceCategory | None = None,
    name: str | None = None,
    is_active: bool | None = None,
    limit: int = 100,
    offset: int = 0,
) -> tuple[list[Resource], int]:
    q = select(Resource)
    if category is not None:
        q = q.where(Resource.category == category)
    if name:
        like = f"%{name.strip()}%"
        q = q.where((Resource.name.ilike(like)) | (Resource.code.ilike(like)))
    if is_active is not None:
        q = q.where(Resource.is_active == is_active)
    total = db.scalar(select(func.count()).select_from(q.subquery()))
    rows = db.scalars(q.order_by(Resource.name).limit(limit).offset(offset)).all()
    return list(rows), total or 0


# ------------------------------------------------------------------ locations


def create_location(db: Session, data: LocationCreate) -> Location:
    if db.get(Organization, data.organization_id) is None:
        raise NotFoundError(f"Organization {data.organization_id} not found")
    location = Location(**data.model_dump())
    db.add(location)
    _commit_or_conflict(db, f"Location '{data.name}' already exists in this organization")
    return location


def list_locations(db: Session, *, organization_id: int | None = None) -> list[Location]:
    q = select(Location).order_by(Location.id)
    if organization_id is not None:
        q = q.where(Location.organization_id == organization_id)
    return list(db.scalars(q).all())


def location(db: Session, location_id: int) -> Location:
    return get_location(db, location_id)


def list_organizations(db: Session) -> list[Organization]:
    return list(db.scalars(select(Organization).order_by(Organization.id)).all())
