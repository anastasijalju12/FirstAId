"""Recommendations: run the ML optimizer, store its proposals, and let users accept/modify/reject.

The ML component only proposes. Accepting a PURCHASE creates a purchase order + expected delivery
(no stock change). Accepting a TRANSFER only marks it ACCEPTED; stock moves when a user records the
transfer with recommendation_id, which marks it COMPLETED.
"""

import uuid
from datetime import date

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.context import acting_user_id
from app.core.errors import BusinessValidationError, ConflictError, MLIntegrationError, NotFoundError
from app.integrations.ml_client import MLClient
from app.models import Batch, InventoryBalance, PurchaseOrder, Recommendation, Supplier
from app.models.enums import RecommendationStatus, RecommendationType
from app.schemas.alerts import AlertRead
from app.schemas.forecasts import ForecastGenerateRequest
from app.schemas.ml import (
    BatchInfo,
    ForecastPoint,
    ModelInfo,
    OptimizationForecast,
    OptimizationLocation,
    OptimizationRequest,
    OptimizationResource,
    OptimizationResponse,
    OtherLocationStock,
    SupplierOfferInfo,
)
from app.schemas.recommendations import (
    AcceptResult,
    OptimizeRequest,
    OptimizeResult,
    RecommendationDecision,
    RecommendationRead,
    RecommendationUpdate,
)
from app.services import alert_service, forecast_service, inventory_service, links, planning_service, procurement_service
from app.services.cutoff import planning_cutoff
from app.services.lookup import get_location, get_resource, get_supplier, check_version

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


def build_optimization_request(
    db: Session, resource_id: int, location_id: int, forecast_run, as_of: date
) -> OptimizationRequest:
    resource = get_resource(db, resource_id)
    location = get_location(db, location_id)
    snapshot = forecast_service.inventory_snapshot(db, [resource_id], location_id, as_of)
    later = inventory_service.consumption_after(db, resource_id, as_of)
    batches = db.scalars(
        select(InventoryBalance)
        .join(Batch, InventoryBalance.batch_id == Batch.id)
        .where(
            InventoryBalance.resource_id == resource_id,
            InventoryBalance.location_id == location_id,
        )
        .order_by(Batch.expiry_date)
    ).all()
    batch_available = {
        b.batch_id: b.quantity - b.reserved_quantity + later.get((location_id, b.batch_id), 0) for b in batches
    }
    usable = inventory_service.usable_available_by_location(db, resource_id, as_of, planning_snapshot=True)
    org_locations = inventory_service.locations_of_org(db, location.organization_id)
    return OptimizationRequest(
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
        ),
        inventory=snapshot,
        batches=[
            BatchInfo(
                batch_id=b.batch_id,
                batch_number=b.batch.batch_number,
                expiry_date=b.batch.expiry_date,
                available_quantity=batch_available[b.batch_id],
            )
            for b in batches
            if batch_available[b.batch_id] > 0
        ],
        supplier_offers=[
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
            OtherLocationStock(location_id=loc.id, name=loc.name, available_stock=usable.get(loc.id, 0))
            for loc in org_locations
            if loc.id != location_id and usable.get(loc.id, 0) > 0
        ],
    )


def _validate_optimization(db: Session, request: OptimizationRequest, response: OptimizationResponse) -> None:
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
    for a in response.alerts:
        if a.resource_id is not None and a.resource_id != request.resource.resource_id:
            raise MLIntegrationError(f"ML alert for unexpected resource {a.resource_id}")


async def optimize(db: Session, ml: MLClient, req: OptimizeRequest, *, as_of: date | None = None) -> OptimizeResult:
    as_of = as_of or planning_cutoff()
    resource = get_resource(db, req.resource_id, require_active=True)
    if not planning_service.is_planned(resource):
        raise BusinessValidationError(
            f"'{resource.name}' is reusable equipment: it is not planned by the ML component"
        )
    get_location(db, req.location_id)

    run = None if req.regenerate_forecast else forecast_service.latest_run(db, req.resource_id, req.location_id)
    if run is None:
        run = (
            await forecast_service.generate_forecast(
                db,
                ml,
                ForecastGenerateRequest(
                    resource_id=req.resource_id, location_id=req.location_id, frequency=req.frequency
                ),
                as_of=as_of,
            )
        ).run

    request = build_optimization_request(db, req.resource_id, req.location_id, run, as_of)
    try:
        response = await ml.optimize(request)
    except MLIntegrationError:
        raise
    except Exception as exc:
        raise MLIntegrationError(f"ML optimization failed: {exc}") from exc
    _validate_optimization(db, request, response)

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
    db.commit()
    return OptimizeResult(
        request_id=request.request_id,
        model_name=response.model.name,
        model_version=response.model.version,
        is_simulated=is_simulated,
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


def _validate_purchase(db: Session, rec: Recommendation):
    get_resource(db, rec.resource_id, require_active=True)
    get_location(db, rec.destination_location_id)
    if rec.supplier_id is None:
        raise BusinessValidationError("A PURCHASE recommendation needs a supplier")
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
        _validate_purchase(db, rec)
    else:
        _validate_transfer(db, rec, check_stock=False)

    after = {k: getattr(rec, k) for k in _TRACKED_FIELDS}
    if after != before:
        if rec.original_values is None:
            rec.original_values = {k: (v.isoformat() if isinstance(v, date) else v) for k, v in before.items()}
        rec.status = RecommendationStatus.MODIFIED
        rec.decided_by_user_id = acting_user_id()
    if note is not None:
        rec.decision_note = note
    db.commit()
    return get_recommendation(db, rec_id)


def accept(db: Session, rec_id: int, data: RecommendationDecision) -> AcceptResult:
    rec = _lock(db, rec_id)
    _require_decidable(rec)
    check_version(rec, data.version, f"Recommendation #{rec_id}")
    purchase_order = None
    if rec.recommendation_type == RecommendationType.PURCHASE:
        offer = _validate_purchase(db, rec)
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
    db.commit()
    return get_recommendation(db, rec_id)
