"""Alerts and recommendations about the same resource at the same location are linked at read time.

An alert says something needs attention (rule-based or ML); a recommendation is a proposed action. They are
matched by (resource, location) rather than stored, so a rule alert (e.g. low stock) links to the optimizer's
proposal for the same place, and links disappear by themselves when the alert is resolved or the proposal decided.
"""

from sqlalchemy import select, tuple_
from sqlalchemy.orm import Session

from app.models import Alert, OptimizationRun, PurchaseRequest, Recommendation
from app.models.enums import AlertStatus, PurchaseRequestStatus, RecommendationStatus
from app.schemas.alerts import AlertBrief, AlertRead, RecommendationBrief
from app.schemas.ml import OptimizationMetadataV2
from app.schemas.recommendations import AlternativeBrief, PlanSummary, RecommendationRead

OPEN_ACTIONS = (RecommendationStatus.PENDING, RecommendationStatus.MODIFIED, RecommendationStatus.ACCEPTED)
UNRESOLVED = (AlertStatus.OPEN, AlertStatus.ACKNOWLEDGED)


def link_alerts(db: Session, alerts: list[AlertRead]) -> list[AlertRead]:
    pairs = {(a.resource_id, a.location_id) for a in alerts if a.resource_id is not None and a.location_id is not None}
    if not pairs:
        return alerts
    recs = db.scalars(
        select(Recommendation)
        .where(
            tuple_(Recommendation.resource_id, Recommendation.destination_location_id).in_(pairs),
            Recommendation.status.in_(OPEN_ACTIONS),
        )
        .order_by(Recommendation.created_at.desc(), Recommendation.id.desc())
    ).all()
    by_pair: dict[tuple[int, int], list[RecommendationBrief]] = {}
    for r in recs:
        by_pair.setdefault((r.resource_id, r.destination_location_id), []).append(RecommendationBrief(
            id=r.id, recommendation_type=r.recommendation_type.value, status=r.status.value,
            suggested_quantity=r.suggested_quantity, unit=r.resource.unit,
            supplier_name=r.supplier.name if r.supplier else None,
            source_location_name=r.source_location.name if r.source_location else None,
            is_simulated=r.is_simulated,
        ))
    open_requests = {
        (rid, lid): req_id
        for req_id, rid, lid in db.execute(
            select(PurchaseRequest.id, PurchaseRequest.resource_id, PurchaseRequest.location_id)
            .where(tuple_(PurchaseRequest.resource_id, PurchaseRequest.location_id).in_(pairs),
                   PurchaseRequest.status == PurchaseRequestStatus.SUBMITTED)
            .order_by(PurchaseRequest.id)
        ).all()
    }
    return [
        a.model_copy(update={"suggested_actions": by_pair.get((a.resource_id, a.location_id), []),
                             "open_request_id": open_requests.get((a.resource_id, a.location_id))})
        if a.status in UNRESOLVED else a
        for a in alerts
    ]


def link_recommendations(db: Session, recs: list[RecommendationRead]) -> list[RecommendationRead]:
    pairs = {(r.resource_id, r.destination_location_id) for r in recs}
    if not pairs:
        return recs
    alerts = db.scalars(
        select(Alert)
        .where(tuple_(Alert.resource_id, Alert.location_id).in_(pairs), Alert.status.in_(UNRESOLVED))
        .order_by(Alert.created_at.desc(), Alert.id.desc())
    ).all()
    by_pair: dict[tuple[int, int], list[AlertBrief]] = {}
    for a in alerts:
        by_pair.setdefault((a.resource_id, a.location_id), []).append(AlertBrief(
            id=a.id, alert_type=a.alert_type, severity=a.severity, status=a.status, title=a.title,
        ))
    undecided = db.scalars(
        select(Recommendation).where(
            tuple_(Recommendation.resource_id, Recommendation.destination_location_id).in_(pairs),
            Recommendation.status.in_((RecommendationStatus.PENDING, RecommendationStatus.MODIFIED)),
        ).order_by(Recommendation.generated_at.desc(), Recommendation.id.desc())
    ).all()
    open_by_pair: dict[tuple[int, int], list[Recommendation]] = {}
    for u in undecided:
        open_by_pair.setdefault((u.resource_id, u.destination_location_id), []).append(u)

    def alternatives(r: RecommendationRead) -> list[AlternativeBrief]:
        if r.status not in (RecommendationStatus.PENDING, RecommendationStatus.MODIFIED):
            return []
        return [
            AlternativeBrief(
                id=o.id, status=o.status, recommendation_type=o.recommendation_type,
                suggested_quantity=o.suggested_quantity, generated_at=o.generated_at,
                is_newer=(o.generated_at, o.id) > (r.generated_at, r.id),
            )
            for o in open_by_pair.get((r.resource_id, r.destination_location_id), [])
            if o.request_id != r.request_id
        ]

    plans = {
        run.request_id: PlanSummary.from_metadata(OptimizationMetadataV2.model_validate(run.response_metadata))
        for run in db.scalars(select(OptimizationRun).where(
            OptimizationRun.request_id.in_({r.request_id for r in recs}), OptimizationRun.schema_version == "2.0"
        ))
        if run.response_metadata
    }
    recs = [r.model_copy(update={"plan": plans.get(r.request_id)}) for r in recs]
    return [
        r.model_copy(update={
            "related_alerts": by_pair.get((r.resource_id, r.destination_location_id), []),
            "alternatives": alternatives(r),
        })
        if r.status in OPEN_ACTIONS else r
        for r in recs
    ]
