from fastapi import APIRouter, BackgroundTasks, Response, status

from app.api.deps import DB, ML
from app.core.errors import NotFoundError
from app.models import PlanningPolicy
from app.schemas.planning import EffectivePolicy, LeadTimeEstimate, PlanningPolicyRead, PlanningPolicyWrite
from app.services import planning_service, recommendation_service

router = APIRouter(tags=["planning"])


@router.get("/planning-policies", response_model=list[PlanningPolicyRead])
def list_policies(db: DB, resource_id: int | None = None, location_id: int | None = None):
    """Stored policy rows: resource defaults (location_id null) and location overrides."""
    return planning_service.list_policies(db, resource_id, location_id)


def _recompute(background: BackgroundTasks, ml, response: Response, resource_id: int, location_id: int | None):
    pairs = recommendation_service.policy_changed_pairs(resource_id, location_id)
    if pairs:
        background.add_task(recommendation_service.recompute_after_policy_change, ml, pairs)
    response.headers["X-Recalculating-Pairs"] = str(len(pairs))


@router.put("/planning-policies", response_model=PlanningPolicyRead)
def save_policy(data: PlanningPolicyWrite, db: DB, ml: ML, background: BackgroundTasks, response: Response):
    """Creates or replaces the row for (resource_id, location_id). Pass `version` when editing an existing row.
    The recommendations of the affected resource/location pairs are then recalculated in the background (same
    supersede rules as any run); the X-Recalculating-Pairs header says how many."""
    saved = planning_service.upsert(db, data)
    _recompute(background, ml, response, data.resource_id, data.location_id)
    return saved


@router.delete("/planning-policies/{policy_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_policy(policy_id: int, db: DB, ml: ML, background: BackgroundTasks, response: Response):
    """Removes a default or an override; the affected pairs are recalculated in the background."""
    row = db.get(PlanningPolicy, policy_id)
    if row is None:
        raise NotFoundError(f"Planning policy {policy_id} not found")
    resource_id, location_id = row.resource_id, row.location_id
    planning_service.delete(db, policy_id)
    _recompute(background, ml, response, resource_id, location_id)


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
