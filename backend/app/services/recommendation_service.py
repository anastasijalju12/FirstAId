"""Recommendations: run the ML optimizer, store its proposals, and let users accept/modify/reject.

The ML component only proposes. Accepting a PURCHASE creates a purchase order + expected delivery
(no stock change). Accepting a TRANSFER only marks it ACCEPTED; stock moves when a user records the
transfer with recommendation_id, which marks it COMPLETED.
"""

import logging
import uuid
from datetime import date, datetime

from pydantic import ValidationError

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.context import acting_user_id
from app.core.errors import BusinessValidationError, ConflictError, MLIntegrationError, NotFoundError
from app.integrations.ml_client import MLClient
from app.models import Batch, InventoryBalance, OptimizationRun, PurchaseOrder, Recommendation, Supplier
from app.models.enums import RecommendationStatus, RecommendationType
from app.schemas.alerts import AlertRead
from app.schemas.forecasts import ForecastGenerateRequest, ForecastRun
from app.schemas.ml import (
    SCHEMA_V2,
    SCHEMA_VERSION,
    BatchInfo,
    BatchQuantity,
    ForecastPoint,
    ModelInfo,
    OptimizationForecast,
    OptimizationLocation,
    OptimizationMetadataV2,
    OptimizationRequest,
    OptimizationResource,
    OptimizationResponse,
    OtherLocationStock,
    PlanningPolicyInfo,
    SupplierOfferInfo,
)
from app.schemas.recommendations import (
    AcceptResult,
    OptimizeRequest,
    OptimizeResult,
    PlanSummary,
    PurchaseOption,
    RecommendationDecision,
    RecommendationRead,
    RecommendationUpdate,
)
from app.services import alert_service, forecast_service, inventory_service, links, planning_service, procurement_service
from app.services.cutoff import planning_cutoff
from app.services.lookup import get_location, get_resource, get_supplier, check_version

log = logging.getLogger(__name__)

DECIDABLE = (RecommendationStatus.PENDING, RecommendationStatus.MODIFIED)


# --------------------------------------------------------------------- reads


def _po_id_for(db: Session, rec_id: int) -> int | None:
    return db.scalar(select(PurchaseOrder.id).where(PurchaseOrder.recommendation_id == rec_id))


def _read(db: Session, rec: Recommendation, *, link: bool = True) -> RecommendationRead:
    read = RecommendationRead.from_model(rec, _po_id_for(db, rec.id))
    return links.link_recommendations(db, [read])[0] if link else read


def get_recommendation(db: Session, rec_id: int) -> RecommendationRead:
    rec = db.scalars(
        select(Recommendation).where(Recommendation.id == rec_id).execution_options(populate_existing=True)
    ).one_or_none()
    if rec is None:
        raise NotFoundError(f"Recommendation {rec_id} not found")
    return _read(db, rec)


def list_recommendations(
    db: Session,
    *,
    status: RecommendationStatus | None = None,
    open_only: bool = False,
    recommendation_type: RecommendationType | None = None,
    resource_id: int | None = None,
    location_id: int | None = None,
    limit: int = 100,
    offset: int = 0,
) -> tuple[list[RecommendationRead], int]:
    q = select(Recommendation)
    if status is not None:
        q = q.where(Recommendation.status == status)
    else:  # superseded proposals are hidden unless asked for explicitly
        q = q.where(Recommendation.status != RecommendationStatus.SUPERSEDED)
    if open_only:
        q = q.where(Recommendation.status.in_(DECIDABLE))
    if recommendation_type is not None:
        q = q.where(Recommendation.recommendation_type == recommendation_type)
    if resource_id is not None:
        q = q.where(Recommendation.resource_id == resource_id)
    if location_id is not None:
        q = q.where(Recommendation.destination_location_id == location_id)
    total = db.scalar(select(func.count()).select_from(q.with_only_columns(Recommendation.id).subquery()))
    rows = db.scalars(q.order_by(Recommendation.created_at.desc(), Recommendation.id.desc()).limit(limit).offset(offset))
    return links.link_recommendations(db, [_read(db, r, link=False) for r in rows.all()]), total or 0


# ------------------------------------------------------------------ optimize


def _batches_at(db: Session, resource_id: int, location_id: int, as_of: date, later: dict) -> list[BatchInfo]:
    """Batches at a location as at the end of the cutoff day (consumption recorded after it added back), FEFO."""
    rows = db.scalars(
        select(InventoryBalance)
        .join(Batch, InventoryBalance.batch_id == Batch.id)
        .where(
            InventoryBalance.resource_id == resource_id,
            InventoryBalance.location_id == location_id,
        )
        .order_by(Batch.expiry_date)
    ).all()
    out = []
    for b in rows:
        available = b.quantity - b.reserved_quantity + later.get((location_id, b.batch_id), 0)
        if available > 0:
            out.append(BatchInfo(batch_id=b.batch_id, batch_number=b.batch.batch_number,
                                 expiry_date=b.batch.expiry_date, available_quantity=available))
    return out


def policy_info(db: Session, resource_id: int, location_id: int) -> tuple[PlanningPolicyInfo | None, int | None]:
    """v2: the complete effective planning policy and its lead time, or (None, None) when any value is missing."""
    policy = planning_service.effective(db, resource_id, location_id)
    if not policy.complete:
        return None, None
    return (
        PlanningPolicyInfo(
            criticality=policy.criticality.value, minimum_required_stock=policy.minimum_required_stock.value,
            coverage_days=policy.coverage_days.value, tracks_expiry=policy.tracks_expiry,
            lead_time_source=policy.lead_time_source,
        ),
        int(policy.lead_time_days.value),
    )


def build_optimization_request(
    db: Session, resource_id: int, location_id: int, forecast_run, as_of: date, *,
    schema_version: str = SCHEMA_VERSION, donor_runs: dict[int, ForecastRun] | None = None,
    exclude_donors: frozenset[int] = frozenset(),
) -> OptimizationRequest:
    """donor_runs (v2): each donor location's forecast at the same cutoff; a donor without one is sent without a
    forecast and the ML side skips it."""
    v2 = schema_version == SCHEMA_V2
    resource = get_resource(db, resource_id)
    location = get_location(db, location_id)
    snapshot = forecast_service.inventory_snapshot(db, [resource_id], location_id, as_of)
    later = inventory_service.consumption_after(db, resource_id, as_of)
    usable = inventory_service.usable_available_by_location(db, resource_id, as_of, planning_snapshot=True)
    org_locations = inventory_service.locations_of_org(db, location.organization_id)
    # The policy goes into the request in both versions; a 1.0 request does not send it (to_wire), but the in-process
    # mock uses it. In 2.0 the lead time sent is the policy's, never the shortest supplier offer.
    policy, lead = policy_info(db, resource_id, location_id)
    if v2:
        snapshot.lead_time_days = lead

    def donor(loc) -> OtherLocationStock:
        base = OtherLocationStock(location_id=loc.id, name=loc.name, available_stock=usable.get(loc.id, 0))
        if not v2:
            return base
        run = (donor_runs or {}).get(loc.id)
        cal = run.calibration if run else None
        donor_snapshot = forecast_service.inventory_snapshot(db, [resource_id], loc.id, as_of)
        batches = _batches_at(db, resource_id, loc.id, as_of, later)
        return base.model_copy(update=dict(
            # The contract: batches (expired ones included) add up to available_stock, as for the recipient.
            available_stock=sum(b.available_quantity for b in batches) if batches else base.available_stock,
            forecast_date=run.forecast_date if run else None,
            daily_forecast=run.daily_forecast if run else None,
            safety_stock=cal["safety_stock"] if cal else None,
            forecast_request_id=run.request_id if run else None,
            batches=batches,
            expected_deliveries=donor_snapshot.expected_deliveries,
        ))

    return OptimizationRequest(
        schema_version=schema_version,
        planning_policy=policy,
        planning_lead_time_days=lead,
        request_id=f"opt-{uuid.uuid4().hex[:16]}",
        as_of_date=as_of,
        resource=OptimizationResource(
            resource_id=resource.id,
            name=resource.name,
            category=resource.category,
            unit=resource.unit,
            category_code=resource.category_code,
        ),
        location=OptimizationLocation(location_id=location.id, name=location.name),
        forecast=OptimizationForecast(
            frequency=forecast_run.frequency,
            forecast_date=forecast_run.forecast_date,
            points=[ForecastPoint(**p.model_dump()) for p in forecast_run.points],
            model=ModelInfo(
                name=forecast_run.model_name,
                version=forecast_run.model_version,
                is_simulated=forecast_run.is_simulated,
            ),
            request_id=forecast_run.request_id,
            daily_forecast=forecast_run.daily_forecast if v2 else None,
            calibration=forecast_run.calibration if v2 else None,
        ),
        inventory=snapshot,
        batches=_batches_at(db, resource_id, location_id, as_of, later),
        # v2: deprecated, sent empty: the ML side no longer chooses a supplier.
        supplier_offers=[] if v2 else [
            SupplierOfferInfo(
                offer_id=o.id,
                supplier_id=o.supplier_id,
                unit_price=float(o.unit_price),
                available_quantity=o.available_quantity,
                lead_time_days=o.lead_time_days,
                minimum_order_quantity=o.minimum_order_quantity,
            )
            for o in procurement_service.current_offers(db, resource_id)
        ],
        other_locations=[
            donor(loc) for loc in org_locations
            if loc.id != location_id and loc.id not in exclude_donors and usable.get(loc.id, 0) > 0
        ],
        metadata={"excluded_donor_location_ids": sorted(exclude_donors)} if exclude_donors else {},
    )


def _validate_optimization(
    db: Session, request: OptimizationRequest, response: OptimizationResponse
) -> OptimizationMetadataV2 | None:
    """Rejects (502, nothing stored) a response that breaks the contract. Returns the parsed v2 metadata."""
    v2 = request.schema_version == SCHEMA_V2
    if response.schema_version != request.schema_version:
        raise MLIntegrationError(
            f"ML optimization answered schema_version {response.schema_version}, requested {request.schema_version}"
        )
    if response.request_id != request.request_id:
        raise MLIntegrationError(f"ML optimization request_id mismatch: {response.request_id}")
    org_id = get_location(db, request.location.location_id).organization_id
    for p in response.recommendations:
        if p.resource_id != request.resource.resource_id:
            raise MLIntegrationError(f"ML recommendation for unexpected resource {p.resource_id}")
        for loc_id in filter(None, (p.destination_location_id, p.source_location_id)):
            try:
                loc = get_location(db, loc_id)
            except NotFoundError as exc:
                raise MLIntegrationError(f"ML recommendation references unknown location {loc_id}") from exc
            if loc.organization_id != org_id:
                raise MLIntegrationError(f"ML recommendation references location {loc_id} of another organization")
        if p.supplier_id is not None and db.get(Supplier, p.supplier_id) is None:
            raise MLIntegrationError(f"ML recommendation references unknown supplier {p.supplier_id}")
        if p.recommendation_type == RecommendationType.PURCHASE:
            if v2 and p.supplier_id is not None:
                raise MLIntegrationError("ML v2 PURCHASE must leave supplier_id null: the user chooses the supplier")
            if not v2 and p.supplier_id is None:
                raise MLIntegrationError("ML v1 PURCHASE recommendation needs supplier_id")
        if v2:
            if p.destination_location_id != request.location.location_id:
                raise MLIntegrationError("ML recommendation is for another destination than requested")
            if p.recommendation_type == RecommendationType.TRANSFER:
                _validate_transfer_batches(request, p)
    for a in response.alerts:
        if a.resource_id is not None and a.resource_id != request.resource.resource_id:
            raise MLIntegrationError(f"ML alert for unexpected resource {a.resource_id}")
    if not v2:
        return None
    try:
        return OptimizationMetadataV2.model_validate(response.metadata)
    except ValidationError as exc:
        raise MLIntegrationError(f"Invalid v2 optimization metadata from ML service: {exc}") from exc


def _validate_transfer_batches(request: OptimizationRequest, p) -> None:
    donor = next((o for o in request.other_locations if o.location_id == p.source_location_id), None)
    if donor is None:
        raise MLIntegrationError(f"ML transfer from location {p.source_location_id}, which was not sent as a donor")
    impact = p.expected_impact or {}
    try:
        moved = [BatchQuantity.model_validate(b) for b in impact.get("batches") or []]
    except ValidationError as exc:
        raise MLIntegrationError(f"Invalid expected_impact.batches in ML transfer: {exc}") from exc
    tracks_expiry = request.planning_policy.tracks_expiry if request.planning_policy else bool(donor.batches)
    if tracks_expiry and not moved:
        raise MLIntegrationError("ML transfer of a batch-tracked resource does not name its batches")
    if not moved:
        return
    available = {b.batch_id: b.available_quantity for b in donor.batches or []}
    for b in moved:
        if b.batch_id not in available:
            raise MLIntegrationError(f"ML transfer uses batch {b.batch_id}, which the donor does not hold")
        if b.quantity > available[b.batch_id]:
            raise MLIntegrationError(f"ML transfer takes {b.quantity} from batch {b.batch_id}, more than available")
    if sum(b.quantity for b in moved) != p.suggested_quantity:
        raise MLIntegrationError("ML transfer batch quantities do not add up to suggested_quantity")


async def optimize(
    db: Session, ml: MLClient, req: OptimizeRequest, *, as_of: date | None = None,
    exclude_donors: frozenset[int] = frozenset(), forecasts_ready: bool = False,
) -> OptimizeResult:
    """exclude_donors: locations not offered as transfer sources (a recompute after the user rejected a transfer
    from them). forecasts_ready: the morning run made every forecast first; use those and never call the forecast
    model here (a pair whose forecast failed fails, a donor without one is sent without a forecast)."""
    as_of = as_of or planning_cutoff()
    resource = get_resource(db, req.resource_id, require_active=True)
    if not planning_service.is_planned(resource):
        raise BusinessValidationError(
            f"'{resource.name}' is reusable equipment: it is not planned by the ML component"
        )
    location = get_location(db, req.location_id)
    version = get_settings().ml_schema_version
    v2 = version == SCHEMA_V2

    async def forecast_for(location_id: int) -> ForecastRun:
        """The latest run for the pair; v2 requires one made at this cutoff with this schema version (a stale one
        is regenerated, never mixed with a fresh snapshot)."""
        run = forecast_service.latest_run(db, req.resource_id, location_id)
        stale = run is None or (v2 and (run.schema_version != SCHEMA_V2 or run.as_of_date != as_of))
        if forecasts_ready:
            if run is None or run.as_of_date != as_of:
                raise BusinessValidationError(f"No forecast at the cutoff {as_of} for location {location_id}")
            return run
        if stale or (req.regenerate_forecast and location_id == req.location_id):
            run = (await forecast_service.generate_forecast(
                db, ml,
                ForecastGenerateRequest(resource_id=req.resource_id, location_id=location_id, frequency=req.frequency),
                as_of=as_of,
            )).run
        return run

    run = await forecast_for(req.location_id)
    donor_runs: dict[int, ForecastRun] = {}
    if v2:
        usable = inventory_service.usable_available_by_location(db, req.resource_id, as_of, planning_snapshot=True)
        for loc in inventory_service.locations_of_org(db, location.organization_id):
            if loc.id != req.location_id and loc.id not in exclude_donors and usable.get(loc.id, 0) > 0:
                try:
                    donor_runs[loc.id] = await forecast_for(loc.id)
                except (MLIntegrationError, BusinessValidationError) as exc:
                    # Sent without a forecast: the ML side skips that donor and reports it in skipped_locations.
                    log.warning("No forecast for donor %s of resource %s: %s", loc.id, req.resource_id, exc)

    request = build_optimization_request(
        db, req.resource_id, req.location_id, run, as_of, schema_version=version, donor_runs=donor_runs,
        exclude_donors=exclude_donors,
    )
    try:
        response = await ml.optimize(request)
    except MLIntegrationError:
        raise
    except Exception as exc:
        raise MLIntegrationError(f"ML optimization failed: {exc}") from exc
    meta = _validate_optimization(db, request, response)

    is_simulated = response.model.is_simulated or ml.is_simulated or run.is_simulated
    # A successful run replaces the PENDING proposals of earlier runs for this resource + destination. MODIFIED ones
    # carry a person's edit and stay; they are shown next to the newer proposal and resolved when one is accepted.
    superseded = db.scalars(
        select(Recommendation)
        .where(
            Recommendation.resource_id == req.resource_id,
            Recommendation.destination_location_id == req.location_id,
            Recommendation.status == RecommendationStatus.PENDING,
        )
        .with_for_update(of=Recommendation)
    ).all()
    for old in superseded:
        old.status = RecommendationStatus.SUPERSEDED
        old.decision_note = f"Superseded by optimization run {request.request_id}"
    recs = []
    for p in response.recommendations:
        rec = Recommendation(
            resource_id=p.resource_id,
            destination_location_id=p.destination_location_id,
            source_location_id=p.source_location_id,
            supplier_id=p.supplier_id,
            recommendation_type=p.recommendation_type,
            suggested_quantity=p.suggested_quantity,
            safety_stock=p.safety_stock,
            order_by=p.order_by,
            reason=p.reason,
            expected_impact=p.expected_impact,
            status=RecommendationStatus.PENDING,
            model_name=response.model.name,
            model_version=response.model.version,
            is_simulated=is_simulated,
            request_id=request.request_id,
            generated_at=response.generated_at,
        )
        db.add(rec)
        recs.append(rec)
    alerts = alert_service.add_ml_alerts(db, response.alerts, is_simulated=is_simulated)
    if not is_simulated:
        alert_service.resolve_stale_simulated_ml_alerts(db, req.resource_id, req.location_id, alerts)
    warnings = meta.warnings if meta else []
    db.add(OptimizationRun(
        request_id=request.request_id, schema_version=request.schema_version, resource_id=req.resource_id,
        location_id=req.location_id, as_of_date=as_of, forecast_request_id=run.request_id,
        recommendation_count=len(recs), alert_count=len(alerts), warnings=warnings or None,
        response_metadata=response.metadata or None, model_name=response.model.name,
        model_version=response.model.version, is_simulated=is_simulated, generated_at=response.generated_at,
    ))
    db.commit()
    return OptimizeResult(
        request_id=request.request_id,
        model_name=response.model.name,
        model_version=response.model.version,
        is_simulated=is_simulated,
        schema_version=request.schema_version,
        warnings=warnings,
        plan=PlanSummary.from_metadata(meta) if meta else None,
        recommendations=links.link_recommendations(db, [_read(db, r, link=False) for r in recs]),
        alerts=links.link_alerts(db, [AlertRead.from_model(a) for a in alerts]),
    )


# ----------------------------------------------------------------- decisions


def _lock(db: Session, rec_id: int) -> Recommendation:
    rec = db.scalars(
        select(Recommendation)
        .where(Recommendation.id == rec_id)
        .with_for_update(of=Recommendation)
        .execution_options(populate_existing=True)
    ).one_or_none()
    if rec is None:
        raise NotFoundError(f"Recommendation {rec_id} not found")
    return rec


def _require_decidable(rec: Recommendation) -> None:
    if rec.status not in DECIDABLE:
        raise ConflictError(
            f"Recommendation {rec.id} is {rec.status.value}; only PENDING or MODIFIED recommendations can be "
            "accepted, modified or rejected"
        )


def _validate_purchase(db: Session, rec: Recommendation, *, require_supplier: bool = True):
    get_resource(db, rec.resource_id, require_active=True)
    get_location(db, rec.destination_location_id)
    if rec.supplier_id is None:
        if not require_supplier:  # ML contract v2: the supplier is chosen on acceptance
            return None
        raise BusinessValidationError("Choose a supplier to accept this PURCHASE recommendation")
    supplier = get_supplier(db, rec.supplier_id, require_active=True)
    offer = procurement_service.current_offer(db, supplier.id, rec.resource_id)
    if offer is None:
        raise BusinessValidationError(f"Supplier '{supplier.name}' has no offer for this resource")
    if rec.suggested_quantity < offer.minimum_order_quantity:
        raise BusinessValidationError(
            f"Quantity {rec.suggested_quantity} is below the supplier's minimum order quantity "
            f"{offer.minimum_order_quantity}"
        )
    if offer.available_quantity is not None and rec.suggested_quantity > offer.available_quantity:
        raise BusinessValidationError(
            f"Quantity {rec.suggested_quantity} exceeds the supplier's available quantity {offer.available_quantity}"
        )
    return offer


def _validate_transfer(db: Session, rec: Recommendation, *, check_stock: bool) -> None:
    get_resource(db, rec.resource_id)
    if rec.source_location_id is None:
        raise BusinessValidationError("A TRANSFER recommendation needs a source location")
    src = get_location(db, rec.source_location_id)
    dst = get_location(db, rec.destination_location_id)
    if src.id == dst.id:
        raise BusinessValidationError("Source and destination locations must differ")
    if src.organization_id != dst.organization_id:
        raise BusinessValidationError("Source and destination must belong to the same organization")
    if check_stock:
        available = inventory_service.usable_available_by_location(db, rec.resource_id).get(src.id, 0)
        if available < rec.suggested_quantity:
            raise ConflictError(
                f"Source location '{src.name}' has only {available} usable units; cannot transfer "
                f"{rec.suggested_quantity}"
            )


_TRACKED_FIELDS = ("suggested_quantity", "supplier_id", "source_location_id", "destination_location_id", "order_by")


def modify(db: Session, rec_id: int, data: RecommendationUpdate) -> RecommendationRead:
    rec = _lock(db, rec_id)
    _require_decidable(rec)
    check_version(rec, data.version, f"Recommendation #{rec_id}")
    changes = data.model_dump(exclude_unset=True, exclude={"version"})
    note = changes.pop("decision_note", None)
    if rec.recommendation_type == RecommendationType.PURCHASE and changes.get("source_location_id") is not None:
        raise BusinessValidationError("source_location_id does not apply to PURCHASE recommendations")
    if rec.recommendation_type == RecommendationType.TRANSFER and changes.get("supplier_id") is not None:
        raise BusinessValidationError("supplier_id does not apply to TRANSFER recommendations")
    for key in ("suggested_quantity", "destination_location_id"):
        if key in changes and changes[key] is None:
            raise BusinessValidationError(f"{key} cannot be null")

    before = {k: getattr(rec, k) for k in _TRACKED_FIELDS}
    for key, value in changes.items():
        setattr(rec, key, value)
    if rec.recommendation_type == RecommendationType.PURCHASE:
        _validate_purchase(db, rec, require_supplier=False)
    else:
        _validate_transfer(db, rec, check_stock=False)

    after = {k: getattr(rec, k) for k in _TRACKED_FIELDS}
    if after != before:
        if rec.original_values is None:
            rec.original_values = {k: (v.isoformat() if isinstance(v, date) else v) for k, v in before.items()}
        rec.status = RecommendationStatus.MODIFIED
        rec.decided_by_user_id = acting_user_id()
        if any(after[k] != before[k] for k in ("suggested_quantity", "source_location_id", "destination_location_id")):
            _flag_plan_siblings(db, rec, f"Recommendation #{rec.id} of the same plan was changed")
    if note is not None:
        rec.decision_note = note
    db.commit()
    return get_recommendation(db, rec_id)


def accept(db: Session, rec_id: int, data: RecommendationDecision, *, ordered_at: datetime | None = None) -> AcceptResult:
    """ordered_at: back-dated order time (demo seed only); default now."""
    rec = _lock(db, rec_id)
    _require_decidable(rec)
    check_version(rec, data.version, f"Recommendation #{rec_id}")
    purchase_order = None
    warnings: list[str] = []
    if rec.recommendation_type == RecommendationType.PURCHASE:
        if data.supplier_id is not None and data.supplier_id != rec.supplier_id:
            if rec.supplier_id is not None and rec.original_values is None:
                rec.original_values = {"supplier_id": rec.supplier_id}
            rec.supplier_id = data.supplier_id
        offer = _validate_purchase(db, rec)
        planned_lead = _planning_lead_time(db, rec)
        if planned_lead is not None and offer.lead_time_days > planned_lead:
            warnings.append(
                f"The chosen supplier's lead time ({offer.lead_time_days} days) is longer than the planning lead time "
                f"the recommendation assumed ({planned_lead} days): the order may arrive too late. Review the plan."
            )
        po = procurement_service._create_purchase_order(
            db,
            supplier_id=rec.supplier_id,
            items=[
                {
                    "resource_id": rec.resource_id,
                    "destination_location_id": rec.destination_location_id,
                    "quantity": rec.suggested_quantity,
                    "unit_price": offer.unit_price,
                    "expected_date": data.expected_date,
                }
            ],
            note=data.note or f"Created from recommendation #{rec.id}",
            recommendation_id=rec.id,
            ordered_at=ordered_at,
        )
        purchase_order = po
    else:
        _validate_transfer(db, rec, check_stock=True)
    rec.status = RecommendationStatus.ACCEPTED
    rec.decided_by_user_id = acting_user_id()
    if data.note:
        rec.decision_note = data.note
    # Undecided proposals for the same resource + destination from OTHER runs are alternatives to this one (e.g. an
    # edited older proposal vs. a newer one): accepting one settles the others. Proposals of the same run (a transfer
    # plus a purchase for the rest) complement each other and stay.
    for other in db.scalars(
        select(Recommendation)
        .where(
            Recommendation.resource_id == rec.resource_id,
            Recommendation.destination_location_id == rec.destination_location_id,
            Recommendation.status.in_(DECIDABLE),
            Recommendation.request_id != rec.request_id,
            Recommendation.id != rec.id,
        )
        .with_for_update(of=Recommendation)
    ).all():
        other.status = RecommendationStatus.SUPERSEDED
        other.decision_note = f"Superseded: recommendation #{rec.id} for the same resource and location was accepted"
    db.commit()
    return AcceptResult(
        recommendation=get_recommendation(db, rec_id),
        warnings=warnings,
        purchase_order=procurement_service.get_purchase_order(db, purchase_order.id) if purchase_order else None,
    )


def reject(db: Session, rec_id: int, data: RecommendationDecision) -> RecommendationRead:
    rec = _lock(db, rec_id)
    _require_decidable(rec)
    check_version(rec, data.version, f"Recommendation #{rec_id}")
    rec.status = RecommendationStatus.REJECTED
    rec.decided_by_user_id = acting_user_id()
    if data.note:
        rec.decision_note = data.note
    _flag_plan_siblings(db, rec, f"Recommendation #{rec.id} of the same plan was rejected")
    db.commit()
    return get_recommendation(db, rec_id)


def _flag_plan_siblings(db: Session, rec: Recommendation, why: str) -> list[Recommendation]:
    """The quantities of one plan (same request_id) assume every action is carried out: when one is rejected or
    changed, the undecided others must be reviewed or recomputed (agreed with the ML side)."""
    siblings = db.scalars(
        select(Recommendation)
        .where(
            Recommendation.request_id == rec.request_id,
            Recommendation.id != rec.id,
            Recommendation.status.in_(DECIDABLE),
        )
        .with_for_update(of=Recommendation)
    ).all()
    for s in siblings:
        s.plan_warning = f"{why}; this quantity assumed the whole plan. Review it or recompute."
    return list(siblings)


def recompute_after_reject(db: Session, rec_id: int) -> int | None:
    """After a TRANSFER is rejected, the pair is re-optimized without that donor (the rest of the plan assumed the
    transfer). Returns the donor to leave out, or None when no recompute is due: the rejected action was a purchase
    (recomputing would propose it again; the plan's other actions are flagged instead), or an accepted transfer for
    the pair is still waiting to be carried out (its stock is not yet visible to the optimizer)."""
    rec = db.get(Recommendation, rec_id)
    if rec is None or rec.status != RecommendationStatus.REJECTED:
        return None
    if rec.recommendation_type != RecommendationType.TRANSFER:
        return None
    waiting_transfer = db.scalar(select(func.count()).where(
        Recommendation.resource_id == rec.resource_id,
        Recommendation.destination_location_id == rec.destination_location_id,
        Recommendation.recommendation_type == RecommendationType.TRANSFER,
        Recommendation.status == RecommendationStatus.ACCEPTED,
    ))
    return None if waiting_transfer else rec.source_location_id


async def recompute_pair(ml: MLClient, resource_id: int, location_id: int, exclude_donor: int) -> None:
    """Background re-optimization of one pair (own session). Failures are logged, the warnings stay."""
    from app.core.database import get_sessionmaker

    with get_sessionmaker()() as db:
        try:
            await optimize(db, ml, OptimizeRequest(resource_id=resource_id, location_id=location_id),
                           exclude_donors=frozenset({exclude_donor}))
            alert_service.evaluate_rules(db)
        except Exception:  # noqa: BLE001 - background job: report, never crash the worker
            db.rollback()
            log.exception("Recompute after rejection failed for resource %s at location %s", resource_id, location_id)


def policy_changed_pairs(resource_id: int, location_id: int | None) -> list[tuple[int, int]]:
    """Pairs whose plan depends on this policy row: the location's pair, or every planned pair of the resource."""
    from app.services.refresh_service import candidate_pairs

    return [(r, loc) for r, loc in candidate_pairs()
            if r == resource_id and (location_id is None or loc == location_id)]


async def recompute_after_policy_change(ml: MLClient, pairs: list[tuple[int, int]]) -> None:
    """Background re-optimization after a planning policy was saved or removed, one session per pair. In 2.0 the
    forecast is made again too (its calibration depends on the policy); in 1.0 the stored forecast is reused."""
    from app.core.database import get_sessionmaker

    regenerate = get_settings().ml_schema_version == SCHEMA_V2
    for resource_id, location_id in pairs:
        with get_sessionmaker()() as db:
            try:
                await optimize(db, ml, OptimizeRequest(resource_id=resource_id, location_id=location_id,
                                                       regenerate_forecast=regenerate))
            except Exception:  # noqa: BLE001 - background job: report, never crash the worker
                db.rollback()
                log.exception("Recompute after policy change failed for resource %s at location %s",
                              resource_id, location_id)
    with get_sessionmaker()() as db:
        try:
            alert_service.evaluate_rules(db)
        except Exception:  # noqa: BLE001
            db.rollback()


def _planning_lead_time(db: Session, rec: Recommendation) -> int | None:
    policy = planning_service.effective(db, rec.resource_id, rec.destination_location_id)
    return int(policy.lead_time_days.value) if policy.lead_time_days.value is not None else None


def purchase_options(db: Session, rec_id: int) -> list[PurchaseOption]:
    """Current supplier offers for a PURCHASE recommendation, cheapest first."""
    rec = db.get(Recommendation, rec_id)
    if rec is None:
        raise NotFoundError(f"Recommendation {rec_id} not found")
    if rec.recommendation_type != RecommendationType.PURCHASE:
        raise BusinessValidationError("Supplier options apply to PURCHASE recommendations only")
    planned_lead = _planning_lead_time(db, rec)
    out = []
    for o in procurement_service.current_offers(db, rec.resource_id):
        if not o.supplier.is_active:
            continue
        q = rec.suggested_quantity
        out.append(PurchaseOption(
            supplier_id=o.supplier_id, supplier_name=o.supplier.name, unit_price=float(o.unit_price),
            lead_time_days=o.lead_time_days, minimum_order_quantity=o.minimum_order_quantity,
            available_quantity=o.available_quantity, estimated_cost=round(q * float(o.unit_price), 2),
            fits_quantity=q >= o.minimum_order_quantity and (o.available_quantity is None or q <= o.available_quantity),
            slower_than_plan=planned_lead is not None and o.lead_time_days > planned_lead,
        ))
    return sorted(out, key=lambda x: (not x.fits_quantity, x.unit_price, x.lead_time_days))
