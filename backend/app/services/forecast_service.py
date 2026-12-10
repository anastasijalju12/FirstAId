"""Forecasting: prepare history for the ML component, call it, validate and store the result."""

import uuid
from datetime import date, datetime, timedelta

from sqlalchemy import func, select
from pydantic import ValidationError
from sqlalchemy.orm import Session

from app.core.config import get_settings

from app.core.errors import BusinessValidationError, MLIntegrationError, NotFoundError
from app.integrations.ml_client import MLClient
from app.models import ConsumptionRecord, Forecast, ForecastRunRecord, Medicine, Resource, StockMovement
from app.models.enums import ForecastFrequency
from app.schemas.forecasts import (
    ForecastGenerateRequest,
    ForecastGenerateResult,
    ForecastPointRead,
    ForecastRead,
    ForecastRun,
    HistoryPoint,
    ResourceForecastView,
)
from app.schemas.ml import (
    SCHEMA_V2,
    ExpectedDeliveryInfo,
    ForecastMetadataV2,
    ForecastRequest,
    ForecastResponse,
    InventorySnapshot,
    Observation,
    PlanningPolicyInfo,
    SeriesDescriptor,
)
from app.services import inventory_service, planning_service, procurement_service
from app.services.cutoff import planning_cutoff
from app.services.lookup import get_location, get_resource


def _week_start(d: date) -> date:
    return d - timedelta(days=d.weekday())


def build_history(
    db: Session,
    resource_ids: list[int],
    location_id: int | None,
    *,
    history_days: int,
    frequency: ForecastFrequency = ForecastFrequency.DAILY,
    as_of: date | None = None,
) -> list[Observation]:
    """Consumption time series from consumption_records (transfers are never included).

    The series starts at the first day the resource was tracked (first stock movement or first recorded
    consumption day) or `history_days` ago, whichever is later; inside that range a day without consumption is a
    real 0. Before tracking started there is no data, so nothing is sent (missing is not zero).
    The last point is `as_of`. Requests to the ML pass the planning cutoff (the last completed day); the default,
    today, is only used for display and may be a partial day.
    """
    as_of = as_of or date.today()
    if not resource_ids:
        return []
    first_q = select(func.min(StockMovement.created_at)).where(StockMovement.resource_id.in_(resource_ids))
    first_c = select(func.min(ConsumptionRecord.date)).where(ConsumptionRecord.resource_id.in_(resource_ids))
    if location_id is not None:
        first_q = first_q.where(StockMovement.location_id == location_id)
        first_c = first_c.where(ConsumptionRecord.location_id == location_id)
    first_moved: datetime | None = db.scalar(first_q)
    starts = [d for d in (first_moved.date() if first_moved else None, db.scalar(first_c)) if d is not None]
    if not starts:
        return []
    start = max(as_of - timedelta(days=history_days - 1), min(starts))
    if start > as_of:
        return []

    q = (
        select(ConsumptionRecord.date, func.sum(ConsumptionRecord.quantity))
        .where(
            ConsumptionRecord.resource_id.in_(resource_ids),
            ConsumptionRecord.date >= start,
            ConsumptionRecord.date <= as_of,
        )
        .group_by(ConsumptionRecord.date)
    )
    if location_id is not None:
        q = q.where(ConsumptionRecord.location_id == location_id)
    by_day = {d: float(qty) for d, qty in db.execute(q).all()}

    days = [start + timedelta(days=i) for i in range((as_of - start).days + 1)]
    if frequency == ForecastFrequency.DAILY:
        return [Observation(date=d, quantity=by_day.get(d, 0.0)) for d in days]
    weeks: dict[date, float] = {}
    for d in days:
        weeks[_week_start(d)] = weeks.get(_week_start(d), 0.0) + by_day.get(d, 0.0)
    return [Observation(date=w, quantity=q) for w, q in sorted(weeks.items())]


def inventory_snapshot(
    db: Session, resource_ids: list[int], location_id: int | None, as_of: date | None = None
) -> InventorySnapshot:
    """Stock for planning at the cutoff `as_of` (default: the planning cutoff, yesterday)."""
    as_of = as_of or planning_cutoff()
    current = reserved = 0
    lead_times = []
    deliveries = []
    for rid in resource_ids:
        later = inventory_service.consumption_after(db, rid, as_of)
        for loc, (q, r) in inventory_service.stock_by_location(db, rid).items():
            if location_id is None or loc == location_id:
                current += q + sum(v for (lc, _), v in later.items() if lc == loc)
                reserved += r
        lead_times += [o.lead_time_days for o in procurement_service.current_offers(db, rid)]
        deliveries += [
            ExpectedDeliveryInfo(
                delivery_id=d.id,
                supplier_id=d.supplier_id,
                expected_date=d.expected_date,
                quantity=d.quantity,
                status=d.status,
                overdue=d.expected_date <= as_of,
            )
            for d in procurement_service.open_deliveries_for(db, rid, location_id)
        ]
    return InventorySnapshot(
        current_stock=current,
        reserved_stock=reserved,
        available_stock=current - reserved,
        lead_time_days=min(lead_times) if lead_times else None,
        expected_deliveries=sorted(deliveries, key=lambda d: d.expected_date),
    )


def _resolve_series(db: Session, req: ForecastGenerateRequest) -> tuple[SeriesDescriptor, list[int]]:
    if req.resource_id is not None:
        resource = get_resource(db, req.resource_id)
        if not planning_service.is_planned(resource):
            raise BusinessValidationError(
                f"'{resource.name}' is reusable equipment: the ML component forecasts consumption of medicines and "
                "consumables, not equipment use"
            )
        return (
            SeriesDescriptor(
                resource_id=resource.id,
                category_code=resource.category_code,
                aggregation_level="PRODUCT",
                unit=resource.unit,
            ),
            [resource.id],
        )
    code = req.category_code.strip().upper()
    resources = db.scalars(
        select(Resource).join(Medicine, Medicine.resource_id == Resource.id).where(Medicine.atc_code.startswith(code))
    ).all()
    if not resources:
        raise NotFoundError(f"No resources with category code {code}")
    units = {r.unit for r in resources}
    if len(units) > 1:
        raise BusinessValidationError(
            f"Resources in category {code} use different units ({', '.join(sorted(units))}); cannot aggregate"
        )
    return (
        SeriesDescriptor(resource_id=None, category_code=code, aggregation_level="CATEGORY", unit=units.pop()),
        [r.id for r in resources],
    )


def _validate_response(request: ForecastRequest, response: ForecastResponse) -> ForecastMetadataV2 | None:
    """Rejects (502, nothing stored) a response that breaks the contract. Returns the parsed v2 metadata."""
    if response.schema_version != request.schema_version:
        raise MLIntegrationError(
            f"ML forecast answered schema_version {response.schema_version}, requested {request.schema_version}"
        )
    if response.request_id != request.request_id:
        raise MLIntegrationError(f"ML forecast request_id mismatch: {response.request_id} != {request.request_id}")
    if response.series.resource_id != request.series.resource_id:
        raise MLIntegrationError("ML forecast is for a different series than requested")
    got = sorted(p.horizon_days for p in response.forecast)
    if got != sorted(request.forecast_horizons):
        raise MLIntegrationError(f"ML forecast horizons {got} do not match requested {request.forecast_horizons}")
    if request.schema_version != SCHEMA_V2:
        return None
    try:
        meta = ForecastMetadataV2.model_validate(response.metadata)
    except ValidationError as exc:
        raise MLIntegrationError(f"Invalid v2 forecast metadata from ML service: {exc}") from exc
    if meta.forecast_date != request.as_of_date + timedelta(days=1):
        raise MLIntegrationError(f"ML forecast_date {meta.forecast_date} is not the day after the cutoff {request.as_of_date}")
    if len(meta.daily_forecast) < max(request.forecast_horizons):
        raise MLIntegrationError("ML daily_forecast is shorter than the longest requested horizon")
    for p in response.forecast:
        total = sum(meta.daily_forecast[: p.horizon_days])
        if abs(total - p.predicted_quantity) > max(0.05, 0.001 * total):
            raise MLIntegrationError(
                f"ML {p.horizon_days}-day total {p.predicted_quantity} is not the sum of the daily forecast ({total:.2f})"
            )
    cal, policy = meta.calibration, request.planning_policy
    if cal is not None:
        if policy is None or request.inventory is None or request.inventory.lead_time_days is None:
            raise MLIntegrationError("ML returned a calibration although no planning policy was sent")
        if (cal.lead_time_days, cal.criticality, cal.minimum_required_stock) != (
            request.inventory.lead_time_days, policy.criticality, policy.minimum_required_stock
        ):
            raise MLIntegrationError("ML calibration is for a different policy than the one sent")
    return meta


def _run_from_rows(rows: list[Forecast], record: ForecastRunRecord | None = None) -> ForecastRun:
    first = rows[0]
    v2 = {}
    if record is not None:
        v2 = dict(
            schema_version=record.schema_version, as_of_date=record.as_of_date, daily_forecast=record.daily_forecast,
            raw_daily_forecast=record.raw_daily_forecast, calibration=record.calibration,
            planning_policy=record.planning_policy, lead_time_days=record.lead_time_days,
            warnings=record.warnings or [],
        )
    return ForecastRun(
        **v2,
        request_id=first.request_id,
        resource_id=first.resource_id,
        location_id=first.location_id,
        category_code=first.category_code,
        aggregation_level=first.aggregation_level,
        frequency=first.frequency,
        forecast_date=first.forecast_date,
        model_name=first.model_name,
        model_version=first.model_version,
        is_simulated=first.is_simulated,
        generated_at=first.generated_at,
        points=[
            ForecastPointRead(
                horizon_days=r.horizon_days,
                predicted_quantity=r.predicted_quantity,
                lower_bound=r.lower_bound,
                upper_bound=r.upper_bound,
            )
            for r in sorted(rows, key=lambda r: r.horizon_days)
        ],
    )


async def generate_forecast(
    db: Session, ml: MLClient, req: ForecastGenerateRequest, *, as_of: date | None = None
) -> ForecastGenerateResult:
    as_of = as_of or planning_cutoff()
    series, resource_ids = _resolve_series(db, req)
    if req.location_id is not None:
        get_location(db, req.location_id)
    history = build_history(
        db, resource_ids, req.location_id, history_days=req.history_days, frequency=req.frequency, as_of=as_of
    )
    version = get_settings().ml_schema_version
    inventory = inventory_snapshot(db, resource_ids, req.location_id, as_of)
    policy_info = None
    if version == SCHEMA_V2:
        # v2: the lead time is the planning policy's (supplier-independent), never the shortest supplier offer.
        inventory.lead_time_days = None
        if series.aggregation_level == "PRODUCT" and req.location_id is not None:
            policy = planning_service.effective(db, series.resource_id, req.location_id)
            if policy.complete:
                inventory.lead_time_days = int(policy.lead_time_days.value)
                policy_info = PlanningPolicyInfo(
                    criticality=policy.criticality.value, minimum_required_stock=policy.minimum_required_stock.value,
                    coverage_days=policy.coverage_days.value, tracks_expiry=policy.tracks_expiry,
                    lead_time_source=policy.lead_time_source,
                )
    request = ForecastRequest(
        schema_version=version,
        request_id=f"fc-{uuid.uuid4().hex[:16]}",
        frequency=req.frequency,
        series=series,
        location_id=req.location_id,
        historical_observations=history,
        forecast_horizons=req.horizons,
        inventory=inventory,
        metadata={"history_days": req.history_days, "as_of_date": as_of.isoformat()},
        as_of_date=as_of if version == SCHEMA_V2 else None,
        planning_policy=policy_info,
    )
    try:
        response = await ml.forecast(request)
    except MLIntegrationError:
        raise
    except Exception as exc:  # any failure of the ML component is reported as 502, never as our own bug
        raise MLIntegrationError(f"ML forecast failed: {exc}") from exc
    meta = _validate_response(request, response)

    is_simulated = response.model.is_simulated or ml.is_simulated
    forecast_date = as_of + timedelta(days=1)
    record = ForecastRunRecord(
        request_id=request.request_id, schema_version=request.schema_version, resource_id=series.resource_id,
        location_id=req.location_id, category_code=series.category_code, aggregation_level=series.aggregation_level,
        frequency=req.frequency, as_of_date=as_of, forecast_date=forecast_date,
        daily_forecast=meta.daily_forecast if meta else None,
        raw_daily_forecast=meta.raw_daily_forecast if meta else None,
        calibration=meta.calibration.model_dump(mode="json") if meta and meta.calibration else None,
        planning_policy=policy_info.model_dump(mode="json") if policy_info else None,
        lead_time_days=inventory.lead_time_days if version == SCHEMA_V2 else None,
        warnings=meta.warnings if meta else None,
        response_metadata=response.metadata or None,
        model_name=response.model.name, model_version=response.model.version, is_simulated=is_simulated,
        generated_at=response.generated_at,
    )
    db.add(record)
    db.flush()
    rows = []
    for p in response.forecast:
        row = Forecast(
            resource_id=series.resource_id,
            location_id=req.location_id,
            category_code=series.category_code,
            aggregation_level=series.aggregation_level,
            frequency=req.frequency,
            horizon_days=p.horizon_days,
            forecast_date=forecast_date,
            predicted_quantity=p.predicted_quantity,
            lower_bound=p.lower_bound,
            upper_bound=p.upper_bound,
            model_name=response.model.name,
            model_version=response.model.version,
            is_simulated=is_simulated,
            request_id=request.request_id,
            generated_at=response.generated_at,
            forecast_run_id=record.id,
        )
        db.add(row)
        rows.append(row)
    db.commit()
    return ForecastGenerateResult(
        run=_run_from_rows(rows, record),
        history=[HistoryPoint(date=o.date, quantity=o.quantity) for o in history],
    )


def latest_run(db: Session, resource_id: int, location_id: int | None) -> ForecastRun | None:
    loc_cond = Forecast.location_id.is_(None) if location_id is None else Forecast.location_id == location_id
    request_id = db.scalar(
        select(Forecast.request_id)
        .where(Forecast.resource_id == resource_id, loc_cond)
        .order_by(Forecast.generated_at.desc(), Forecast.id.desc())
        .limit(1)
    )
    if request_id is None:
        return None
    return run_by_request_id(db, request_id)


def run_by_request_id(db: Session, request_id: str) -> ForecastRun:
    rows = db.scalars(select(Forecast).where(Forecast.request_id == request_id)).all()
    record = db.scalar(select(ForecastRunRecord).where(ForecastRunRecord.request_id == request_id))
    return _run_from_rows(list(rows), record)


def latest_runs(db: Session, limit: int = 10) -> list[ForecastRun]:
    request_ids = db.execute(
        select(Forecast.request_id, func.max(Forecast.generated_at).label("g"))
        .group_by(Forecast.request_id)
        .order_by(func.max(Forecast.generated_at).desc())
        .limit(limit)
    ).all()
    runs = []
    for rid, _ in request_ids:
        runs.append(run_by_request_id(db, rid))
    return runs


def list_forecasts(
    db: Session,
    *,
    resource_id: int | None = None,
    location_id: int | None = None,
    category_code: str | None = None,
    limit: int = 200,
    offset: int = 0,
) -> list[ForecastRead]:
    q = select(Forecast)
    if resource_id is not None:
        q = q.where(Forecast.resource_id == resource_id)
    if location_id is not None:
        q = q.where(Forecast.location_id == location_id)
    if category_code is not None:
        q = q.where(Forecast.category_code == category_code)
    rows = db.scalars(
        q.order_by(Forecast.generated_at.desc(), Forecast.horizon_days).limit(limit).offset(offset)
    ).all()
    return [ForecastRead.model_validate(r) for r in rows]


def resource_view(
    db: Session, resource_id: int, location_id: int | None, history_days: int = 90
) -> ResourceForecastView:
    resource = get_resource(db, resource_id)
    if location_id is not None:
        get_location(db, location_id)
    history = build_history(db, [resource_id], location_id, history_days=history_days)
    return ResourceForecastView(
        resource_id=resource_id,
        location_id=location_id,
        unit=resource.unit,
        history=[HistoryPoint(date=o.date, quantity=o.quantity) for o in history],
        latest_run=latest_run(db, resource_id, location_id),
    )
