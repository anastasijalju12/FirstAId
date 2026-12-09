"""Small helpers to load entities or raise NotFound/validation errors."""

from sqlalchemy.orm import Session

from app.core.errors import BusinessValidationError, ConflictError, NotFoundError, StaleVersionError
from app.models import Batch, Location, Resource, Supplier


def get_resource(db: Session, resource_id: int, *, require_active: bool = False) -> Resource:
    resource = db.get(Resource, resource_id)
    if resource is None:
        raise NotFoundError(f"Resource {resource_id} not found")
    if require_active and not resource.is_active:
        raise ConflictError(f"Resource {resource_id} ({resource.name}) is inactive")
    return resource


def get_location(db: Session, location_id: int) -> Location:
    location = db.get(Location, location_id)
    if location is None:
        raise NotFoundError(f"Location {location_id} not found")
    return location


def get_supplier(db: Session, supplier_id: int, *, require_active: bool = False) -> Supplier:
    supplier = db.get(Supplier, supplier_id)
    if supplier is None:
        raise NotFoundError(f"Supplier {supplier_id} not found")
    if require_active and not supplier.is_active:
        raise ConflictError(f"Supplier {supplier_id} ({supplier.name}) is inactive")
    return supplier


def get_batch_of_resource(db: Session, batch_id: int, resource_id: int) -> Batch:
    batch = db.get(Batch, batch_id)
    if batch is None:
        raise NotFoundError(f"Batch {batch_id} not found")
    if batch.resource_id != resource_id:
        raise BusinessValidationError(f"Batch {batch_id} does not belong to resource {resource_id}")
    return batch


def check_version(obj, version: int | None, what: str) -> None:
    """Optimistic locking: the client sends the version it read. None = the client did not send one (not checked;
    a concurrent change is then still caught by the version column itself when saving)."""
    if version is not None and obj.version != version:
        raise StaleVersionError(f"{what} was changed by someone else in the meantime; reload and try again")
