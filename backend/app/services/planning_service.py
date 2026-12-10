"""Planning policies (ML contract v2 `planning_policy`): per resource, overridable per location.

Nothing is invented: a value unknown at both levels stays unknown, and such a pair gets a forecast only.
Reusable equipment is not planned by the ML component (person 2's decision, 10.12.2026).
"""

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import BusinessValidationError, NotFoundError
from app.models import Location, PlanningPolicy, Resource
from app.models.enums import LeadTimeSource, requires_batches
from app.models.enums import ResourceCategory
from app.schemas.planning import EffectivePolicy, LeadTimeEstimate, PlanningPolicyRead, PlanningPolicyWrite, PolicyValue
from app.services import procurement_service
from app.services.lookup import check_version, get_location, get_resource

POLICY_FIELDS = ("criticality", "minimum_required_stock", "coverage_days", "lead_time_days")


def is_planned(resource: Resource) -> bool:
    """Consumable resources (medicines) are planned by the ML component; reusable equipment is not."""
    return resource.category != ResourceCategory.MEDICAL_EQUIPMENT


def tracks_expiry(resource: Resource) -> bool:
    return requires_batches(resource.category)


def _read(p: PlanningPolicy) -> PlanningPolicyRead:
    return PlanningPolicyRead(
        id=p.id, version=p.version, resource_id=p.resource_id, resource_name=p.resource.name,
        location_id=p.location_id, location_name=p.location.name if p.location else None,
        criticality=p.criticality, minimum_required_stock=p.minimum_required_stock, coverage_days=p.coverage_days,
        lead_time_days=p.lead_time_days, lead_time_source=p.lead_time_source, is_synthetic=p.is_synthetic,
        note=p.note, updated_at=p.updated_at, updated_by_name=p.updated_by.full_name if p.updated_by else None,
    )


def _row(db: Session, resource_id: int, location_id: int | None) -> PlanningPolicy | None:
    cond = PlanningPolicy.location_id.is_(None) if location_id is None else PlanningPolicy.location_id == location_id
    return db.scalar(select(PlanningPolicy).where(PlanningPolicy.resource_id == resource_id, cond))


def list_policies(db: Session, resource_id: int | None = None, location_id: int | None = None) -> list[PlanningPolicyRead]:
    q = select(PlanningPolicy).join(Resource, Resource.id == PlanningPolicy.resource_id)
    if resource_id is not None:
        q = q.where(PlanningPolicy.resource_id == resource_id)
    if location_id is not None:
        q = q.where(PlanningPolicy.location_id == location_id)
    rows = db.scalars(q.order_by(Resource.name, PlanningPolicy.location_id.nulls_first())).all()
    return [_read(p) for p in rows]


def upsert(db: Session, data: PlanningPolicyWrite) -> PlanningPolicyRead:
    resource = get_resource(db, data.resource_id)
    if not is_planned(resource):
        raise BusinessValidationError(
            f"'{resource.name}' is reusable equipment: it is not planned by the ML component, so it has no planning policy"
        )
    if data.location_id is not None:
        get_location(db, data.location_id)
    row = db.scalar(
        select(PlanningPolicy)
        .where(PlanningPolicy.resource_id == data.resource_id,
               PlanningPolicy.location_id.is_(None) if data.location_id is None
               else PlanningPolicy.location_id == data.location_id)
        .with_for_update(of=PlanningPolicy)
    )
    if row is None:
        row = PlanningPolicy(resource_id=data.resource_id, location_id=data.location_id)
        db.add(row)
    else:
        check_version(row, data.version, "planning policy")
    for field in (*POLICY_FIELDS, "lead_time_source", "note"):
        setattr(row, field, getattr(data, field))
    row.is_synthetic = False  # a person set it
    db.commit()
    db.refresh(row)
    return _read(row)


def delete(db: Session, policy_id: int) -> None:
    row = db.get(PlanningPolicy, policy_id)
    if row is None:
        raise NotFoundError(f"Planning policy {policy_id} not found")
    db.delete(row)
    db.commit()


def effective(db: Session, resource_id: int, location_id: int) -> EffectivePolicy:
    resource = get_resource(db, resource_id)
    location = get_location(db, location_id)
    default, local = _row(db, resource_id, None), _row(db, resource_id, location_id)
    values: dict[str, PolicyValue] = {}
    for field in POLICY_FIELDS:
        if local is not None and getattr(local, field) is not None:
            values[field] = PolicyValue(value=getattr(local, field), source="LOCATION")
        elif default is not None and getattr(default, field) is not None:
            values[field] = PolicyValue(value=getattr(default, field), source="RESOURCE")
        else:
            values[field] = PolicyValue(value=None, source=None)
    lt = values["lead_time_days"]
    lt_row = local if lt.source == "LOCATION" else default if lt.source == "RESOURCE" else None
    lt_source = lt_row.lead_time_source if lt_row is not None else None
    supported = is_planned(resource)
    missing = [f for f in POLICY_FIELDS if values[f].value is None] if supported else []
    warnings = []
    if not supported:
        warnings.append("Reusable equipment is not planned by the ML component.")
    if lt_source == LeadTimeSource.SUPPLIER_OFFER_ESTIMATE:
        warnings.append("Lead time is a temporary estimate from current supplier offers (optimistic); "
                        "review the recommendation when a supplier with a longer lead time is chosen.")
    used = [r for r in (default, local) if r is not None]
    synthetic = any(r.is_synthetic for r in used)
    if synthetic:
        warnings.append("Policy values are synthetic demo values, not an institution's policy.")
    return EffectivePolicy(
        resource_id=resource.id, resource_name=resource.name, category=resource.category,
        location_id=location.id, location_name=location.name, supported=supported,
        tracks_expiry=tracks_expiry(resource), lead_time_source=lt_source, is_synthetic=synthetic,
        missing=missing, warnings=warnings, complete=supported and not missing,
        default_policy_id=default.id if default else None, default_policy_version=default.version if default else None,
        location_policy_id=local.id if local else None, location_policy_version=local.version if local else None,
        **values,
    )


def overview(db: Session) -> list[EffectivePolicy]:
    """Effective policy of every (resource, location) pair the daily run plans."""
    from app.services.refresh_service import candidate_pairs

    return [effective(db, r, loc) for r, loc in candidate_pairs()]


def lead_time_from_offers(db: Session, resource_id: int) -> LeadTimeEstimate:
    """The shortest lead time among current offers: only a temporary, clearly labelled demo stand-in."""
    get_resource(db, resource_id)
    offers = procurement_service.current_offers(db, resource_id)
    days = [o.lead_time_days for o in offers if o.lead_time_days and o.lead_time_days > 0]
    value = min(min(days), 30) if days else None
    return LeadTimeEstimate(
        resource_id=resource_id, lead_time_days=value, supplier_count=len(offers),
        note=("Shortest lead time among current supplier offers. Optimistic: use only as a temporary estimate "
              "and confirm it is realistic." if value else "No current supplier offer with a lead time."),
    )
