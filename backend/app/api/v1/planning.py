from fastapi import APIRouter, status

from app.api.deps import DB
from app.schemas.planning import EffectivePolicy, LeadTimeEstimate, PlanningPolicyRead, PlanningPolicyWrite
from app.services import planning_service

router = APIRouter(tags=["planning"])


@router.get("/planning-policies", response_model=list[PlanningPolicyRead])
def list_policies(db: DB, resource_id: int | None = None, location_id: int | None = None):
    """Stored policy rows: resource defaults (location_id null) and location overrides."""
    return planning_service.list_policies(db, resource_id, location_id)


@router.put("/planning-policies", response_model=PlanningPolicyRead)
def save_policy(data: PlanningPolicyWrite, db: DB):
    """Creates or replaces the row for (resource_id, location_id). Pass `version` when editing an existing row."""
    return planning_service.upsert(db, data)


@router.delete("/planning-policies/{policy_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_policy(policy_id: int, db: DB):
    planning_service.delete(db, policy_id)


@router.get("/planning-policies/effective", response_model=EffectivePolicy)
def effective_policy(resource_id: int, location_id: int, db: DB):
    return planning_service.effective(db, resource_id, location_id)


@router.get("/planning-policies/overview", response_model=list[EffectivePolicy])
def overview(db: DB):
    """Effective policy of every pair the daily run plans, with what is still missing."""
    return planning_service.overview(db)


@router.get("/planning-policies/lead-time-estimate", response_model=LeadTimeEstimate)
def lead_time_estimate(resource_id: int, db: DB):
    return planning_service.lead_time_from_offers(db, resource_id)
