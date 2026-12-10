import asyncio

from fastapi import APIRouter, BackgroundTasks, Query, Response, status

from app.api.deps import DB, ML, Limit, Offset, refresh_alerts, set_total
from app.models.enums import JobTrigger, RecommendationStatus, RecommendationType
from app.schemas.recommendations import (
    AcceptResult,
    OptimizeRequest,
    PurchaseOption,
    OptimizeResult,
    RecommendationDecision,
    RecommendationRead,
    RecommendationUpdate,
)
from app.schemas.jobs import JobRunRead, RefreshStatus
from app.services import recommendation_service, refresh_service

router = APIRouter(prefix="/recommendations", tags=["recommendations"])


@router.get("", response_model=list[RecommendationRead])
def list_recommendations(
    db: DB,
    response: Response,
    status_: RecommendationStatus | None = Query(default=None, alias="status"),
    open_only: bool = False,
    recommendation_type: RecommendationType | None = None,
    resource_id: int | None = None,
    location_id: int | None = None,
    limit: Limit = 100,
    offset: Offset = 0,
):
    items, total = recommendation_service.list_recommendations(
        db,
        status=status_,
        open_only=open_only,
        recommendation_type=recommendation_type,
        resource_id=resource_id,
        location_id=location_id,
        limit=limit,
        offset=offset,
    )
    set_total(response, total)
    return items


@router.post("/generate", response_model=OptimizeResult, status_code=status.HTTP_201_CREATED)
async def generate_recommendations(data: OptimizeRequest, db: DB, ml: ML):
    """Run the ML optimizer for one resource at one location (uses the latest forecast, generating one
    if none exists) and store its proposals as PENDING recommendations."""
    result = await recommendation_service.optimize(db, ml, data)
    refresh_alerts(db)
    return result


@router.post("/refresh-all", response_model=JobRunRead)
async def refresh_all_recommendations(ml: ML):
    """Forecast + optimize every active resource at every location with stock or movements (the same work as the
    daily run). One failing pair does not stop the others: see summary.failed / summary.failures. 409 while a
    refresh is already running."""
    return await asyncio.to_thread(refresh_service.run_blocking, ml, JobTrigger.MANUAL)


@router.get("/refresh-all/status", response_model=RefreshStatus)
def refresh_all_status():
    """Daily schedule, whether a refresh is running, and the last automatic and last overall run."""
    return refresh_service.status()


@router.get("/{rec_id}", response_model=RecommendationRead)
def recommendation_detail(rec_id: int, db: DB):
    return recommendation_service.get_recommendation(db, rec_id)


@router.get("/{rec_id}/supplier-options", response_model=list[PurchaseOption])
def supplier_options(rec_id: int, db: DB):
    """PURCHASE: current supplier offers to choose from on acceptance (ML contract v2 proposes no supplier)."""
    return recommendation_service.purchase_options(db, rec_id)


@router.patch("/{rec_id}", response_model=RecommendationRead)
def modify_recommendation(rec_id: int, data: RecommendationUpdate, db: DB):
    """Change quantity/supplier/locations/order_by. Status becomes MODIFIED; original values are kept."""
    return recommendation_service.modify(db, rec_id, data)


@router.post("/{rec_id}/accept", response_model=AcceptResult)
def accept_recommendation(rec_id: int, db: DB, data: RecommendationDecision | None = None):
    """PURCHASE: creates a purchase order + expected delivery (stock changes only on receipt).
    TRANSFER: marks ACCEPTED; execute it via POST /inventory/transfers with recommendation_id."""
    result = recommendation_service.accept(db, rec_id, data or RecommendationDecision())
    refresh_alerts(db)
    return result


@router.post("/{rec_id}/reject", response_model=RecommendationRead)
def reject_recommendation(
    rec_id: int, db: DB, ml: ML, background: BackgroundTasks, data: RecommendationDecision | None = None
):
    """Rejecting one action of a plan flags the plan's other undecided actions (plan_warning). Rejecting a TRANSFER
    also re-optimizes the pair in the background without that donor, unless an accepted transfer for it is still
    waiting to be carried out."""
    result = recommendation_service.reject(db, rec_id, data or RecommendationDecision())
    refresh_alerts(db)
    donor = recommendation_service.recompute_after_reject(db, rec_id)
    if donor is not None:
        background.add_task(recommendation_service.recompute_pair, ml, result.resource_id,
                            result.destination_location_id, donor)
    return result
