"""Forecasting: prepare history for the ML component, call it, validate and store the result."""

import uuid
from datetime import date, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.errors import BusinessValidationError, MLIntegrationError, NotFoundError
from app.integrations.ml_client import MLClient
from app.models import ConsumptionRecord, Forecast, Medicine, Resource, StockMovement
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
    ExpectedDeliveryInfo,
    ForecastRequest,
    ForecastResponse,
    InventorySnapshot,
    Observation,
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


def _validate_response(request: ForecastRequest, response: ForecastResponse) -> None:
    if response.request_id != request.request_id:
        raise MLIntegrationError(f"ML forecast request_id mismatch: {response.request_id} != {request.request_id}")
    if response.series.resource_id != request.series.resource_id:
        raise MLIntegrationError("ML forecast is for a different series than requested")
    got = sorted(p.horizon_days for p in response.forecast)
    if got != sorted(request.forecast_horizons):
        raise MLIntegrationError(f"ML forecast horizons {got} do not match requested {request.forecast_horizons}")


def _run_from_rows(rows: list[Forecast]) -> ForecastRun:
    first = rows[0]
    return ForecastRun(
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
    request = ForecastRequest(
        request_id=f"fc-{uuid.uuid4().hex[:16]}",
        frequency=req.frequency,
        series=series,
        location_id=req.location_id,
        historical_observations=history,
        forecast_horizons=req.horizons,
        inventory=inventory_snapshot(db, resource_ids, req.location_id, as_of),
        metadata={"history_days": req.history_days, "as_of_date": as_of.isoformat()},
    )
    try:
        response = await ml.forecast(request)
    except MLIntegrationError:
        raise
    except Exception as exc:  # any failure of the ML component is reported as 502, never as our own bug
        raise MLIntegrationError(f"ML forecast failed: {exc}") from exc
    _validate_response(request, response)

    is_simulated = response.model.is_simulated or ml.is_simulated
    forecast_date = as_of + timedelta(days=1)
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
        )
        db.add(row)
        rows.append(row)
    db.commit()
    return ForecastGenerateResult(
        run=_run_from_rows(rows),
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
    rows = db.scalars(select(Forecast).where(Forecast.request_id == request_id)).all()
    return _run_from_rows(list(rows))


def latest_runs(db: Session, limit: int = 10) -> list[ForecastRun]:
    request_ids = db.execute(
        select(Forecast.request_id, func.max(Forecast.generated_at).label("g"))
        .group_by(Forecast.request_id)
        .order_by(func.max(Forecast.generated_at).desc())
        .limit(limit)
    ).all()
    runs = []
    for rid, _ in request_ids:
        rows = db.scalars(select(Forecast).where(Forecast.request_id == rid)).all()
        runs.append(_run_from_rows(list(rows)))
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
