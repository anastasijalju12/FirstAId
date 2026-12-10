"""Mock ML component. NOT a model: simple arithmetic so the app can be demonstrated end to end
before person 2's module exists. Every response is flagged is_simulated=True and named MOCK_*.
"""

import math
from datetime import date, datetime, timedelta, timezone

from app.integrations.ml_client import MLClient
from app.models.enums import AlertSeverity, AlertType, ForecastFrequency, RecommendationType
from app.schemas.ml import (
    SCHEMA_V2,
    AlertProposal,
    BatchInfo,
    Calibration,
    ForecastMetadataV2,
    SafetyStockDetails,
    ForecastPoint,
    ForecastRequest,
    ForecastResponse,
    ForecastSeriesEcho,
    ModelInfo,
    OptimizationMetadataV2,
    OptimizationRequest,
    OptimizationResponse,
    RecommendationProposal,
)

MOCK_FORECAST_MODEL = ModelInfo(name="MOCK_MODEL", version="1.0", is_simulated=True)
MOCK_FORECAST_V2_MODEL = ModelInfo(name="MOCK_MODEL", version="2.0", is_simulated=True)
MOCK_OPTIMIZER_MODEL = ModelInfo(name="MOCK_OPTIMIZER", version="1.0", is_simulated=True)
MOCK_OPTIMIZER_V2_MODEL = ModelInfo(name="MOCK_OPTIMIZER", version="2.0", is_simulated=True)
REVIEW_PERIOD_DAYS = 14
# The ML side's illustrative service-level targets per criticality (not medical standards).
SERVICE_LEVELS = {"LOW": 0.90, "MEDIUM": 0.95, "HIGH": 0.99, "CRITICAL": 0.999}


def _daily_rate_from_points(points: list[ForecastPoint]) -> float:
    if not points:
        return 0.0
    # Use the horizon closest to 14 days as the rate estimate.
    p = min(points, key=lambda x: abs(x.horizon_days - 14))
    return p.predicted_quantity / p.horizon_days


class MockMLClient(MLClient):
    is_simulated = True

    async def forecast(self, request: ForecastRequest) -> ForecastResponse:
        obs = request.historical_observations[-28:] if request.frequency == ForecastFrequency.DAILY else (
            request.historical_observations[-4:]
        )
        days_per_period = 1 if request.frequency == ForecastFrequency.DAILY else 7
        rate = (sum(o.quantity for o in obs) / (len(obs) * days_per_period)) if obs else 0.0
        if request.schema_version == SCHEMA_V2:
            return self._forecast_v2(request, rate)
        points = []
        for h in request.forecast_horizons:
            predicted = round(rate * h, 1)
            points.append(
                ForecastPoint(
                    horizon_days=h,
                    predicted_quantity=predicted,
                    lower_bound=round(predicted * 0.85, 1),
                    upper_bound=round(predicted * 1.15, 1),
                )
            )
        return ForecastResponse(
            request_id=request.request_id,
            series=ForecastSeriesEcho(
                resource_id=request.series.resource_id,
                category_code=request.series.category_code,
                aggregation_level=request.series.aggregation_level,
            ),
            forecast=points,
            model=MOCK_FORECAST_MODEL,
            generated_at=datetime.now(timezone.utc),
            metadata={"note": "SIMULATED: average of recent observations x horizon, +/-15% band"},
        )

    def _forecast_v2(self, request: ForecastRequest, rate: float) -> ForecastResponse:
        steps = max(30, max(request.forecast_horizons))
        daily = [round(rate, 3)] * steps
        calibration = None
        warnings = ["SIMULATED: constant average daily rate, not a model; calibration values are illustrative."]
        policy, lead = request.planning_policy, request.inventory.lead_time_days if request.inventory else None
        if policy is not None and lead is not None:
            safety = max(policy.minimum_required_stock, math.ceil(rate * lead * 0.5))
            calibration = Calibration(
                alpha=0.0, historical_bias=0.0, backtesting_windows=0, lead_time_days=lead,
                criticality=policy.criticality, minimum_required_stock=policy.minimum_required_stock,
                safety_stock=safety, reorder_point=math.ceil(sum(daily[:lead]) + safety),
                safety_stock_details=SafetyStockDetails(
                    safety_stock=safety, statistical_stock=None, service_level=SERVICE_LEVELS[policy.criticality],
                    sample_size=0, method="SIMULATED", limited_data=True,
                ),
            )
        else:
            warnings.append("No complete planning policy or lead time: calibration unavailable, forecast only.")
        meta = ForecastMetadataV2(
            forecast_date=request.as_of_date + timedelta(days=1), daily_forecast=daily, raw_daily_forecast=daily,
            calibration=calibration, warnings=warnings,
        )
        return ForecastResponse(
            schema_version=SCHEMA_V2,
            request_id=request.request_id,
            series=ForecastSeriesEcho(
                resource_id=request.series.resource_id,
                category_code=request.series.category_code,
                aggregation_level=request.series.aggregation_level,
            ),
            forecast=[ForecastPoint(horizon_days=h, predicted_quantity=round(sum(daily[:h]), 2))
                      for h in request.forecast_horizons],
            model=MOCK_FORECAST_V2_MODEL,
            generated_at=datetime.now(timezone.utc),
            metadata=meta.model_dump(mode="json"),
        )

    async def optimize(self, request: OptimizationRequest) -> OptimizationResponse:
        if request.schema_version == SCHEMA_V2:
            return self._optimize_v2(request)
        as_of: date = request.as_of_date
        rate = _daily_rate_from_points(request.forecast.points)
        # With a complete planning policy (passed in-process; not part of the 1.0 wire format) the mock follows it:
        # target = max(minimum required stock, safety stock) + forecast demand over (lead time + coverage days).
        policy = request.planning_policy if request.planning_lead_time_days is not None else None
        if policy is not None:
            lead = request.planning_lead_time_days
            cover_days = lead + policy.coverage_days
        else:
            lead = request.inventory.lead_time_days
            if lead is None:
                lead = min((o.lead_time_days for o in request.supplier_offers), default=7)
            cover_days = lead + REVIEW_PERIOD_DAYS
        horizon_end = as_of + timedelta(days=cover_days)

        # Stock in batches that expire before the end of the horizon does not count (expiry = last usable day).
        if request.batches:
            usable = sum(b.available_quantity for b in request.batches
                         if b.expiry_date is None or b.expiry_date >= horizon_end)
        else:
            usable = request.inventory.available_stock
        # Overdue deliveries are not counted as arriving.
        arriving = [d for d in request.inventory.expected_deliveries if not d.overdue]
        incoming = sum(d.quantity for d in arriving if d.expected_date <= horizon_end)
        incoming_in_lead = sum(d.quantity for d in arriving if d.expected_date <= as_of + timedelta(days=lead))
        statistical = math.ceil(rate * 7 * 0.5)
        safety_stock = max(policy.minimum_required_stock, statistical) if policy else statistical
        need = math.ceil(rate * cover_days + safety_stock - usable - incoming)
        if policy is not None:
            basis = (f"Planning policy: minimum stock {policy.minimum_required_stock}, lead time {lead} days, "
                     f"coverage {policy.coverage_days} days ({policy.criticality.value.lower()} criticality).")
        else:
            basis = ("No complete planning policy: default rule (shortest supplier lead time + 14 days, "
                     "safety stock = half a week of demand).")
        days_until_stockout = (usable / rate) if rate > 0 else None
        order_by = as_of + timedelta(days=max(0, int(days_until_stockout or 0) - lead)) if rate > 0 else None

        recs: list[RecommendationProposal] = []
        if need > 0:
            # 1.0 sends no donor forecasts, so the mock only moves stock from a location that holds more than the
            # destination (never from one that is itself shorter), and at most 30% of it.
            donors = sorted((o for o in request.other_locations if o.available_stock > usable),
                            key=lambda o: o.available_stock, reverse=True)
            if donors:
                donor = donors[0]
                transferable = int(donor.available_stock * 0.3)
                qty = min(need, transferable)
                if qty >= 1:
                    recs.append(RecommendationProposal(
                        recommendation_type=RecommendationType.TRANSFER,
                        resource_id=request.resource.resource_id,
                        destination_location_id=request.location.location_id,
                        source_location_id=donor.location_id,
                        suggested_quantity=qty,
                        safety_stock=safety_stock,
                        order_by=order_by,
                        reason=f"[SIMULATED] Location {donor.name or donor.location_id} has "
                               f"{donor.available_stock} {request.resource.unit} available; "
                               f"moving {qty} covers part of the projected gap. {basis}",
                        expected_impact={"covers_quantity": qty, "simulated": True},
                    ))
                    need -= qty
            if need > 0:
                candidates = [
                    o for o in request.supplier_offers
                    if o.available_quantity is None or o.available_quantity >= max(need, o.minimum_order_quantity)
                ]
                partial = False
                if not candidates:  # no offer covers it all: order what the largest offer can supply
                    largest = max(request.supplier_offers, key=lambda o: o.available_quantity or 0, default=None)
                    candidates = [largest] if largest is not None else []
                    partial = bool(candidates)
                if candidates:
                    best = min(candidates, key=lambda o: (o.unit_price, o.lead_time_days))
                    qty = max(need, best.minimum_order_quantity)
                    if partial and best.available_quantity is not None:
                        qty = best.available_quantity
                if candidates and qty >= 1:
                    recs.append(RecommendationProposal(
                        recommendation_type=RecommendationType.PURCHASE,
                        resource_id=request.resource.resource_id,
                        destination_location_id=request.location.location_id,
                        supplier_id=best.supplier_id,
                        suggested_quantity=qty,
                        safety_stock=safety_stock,
                        order_by=order_by,
                        reason=f"[SIMULATED] Projected demand over {cover_days} days "
                               f"({rate * cover_days:.0f} {request.resource.unit}) plus safety stock "
                               f"({safety_stock}) exceeds usable stock ({usable}) and incoming deliveries "
                               f"({incoming}). {basis}"
                               + (f" No offer covers the full {need}; ordering what this supplier has."
                                  if partial else ""),
                        expected_impact={
                            "estimated_cost": round(qty * best.unit_price, 2),
                            "lead_time_days": best.lead_time_days,
                            "simulated": True,
                        },
                    ))

        alerts: list[AlertProposal] = []
        if rate > 0 and usable + incoming_in_lead < rate * lead:
            alerts.append(AlertProposal(
                alert_type=AlertType.PREDICTED_SHORTAGE,
                severity=AlertSeverity.HIGH,
                resource_id=request.resource.resource_id,
                location_id=request.location.location_id,
                title=f"[SIMULATED] Predicted shortage of {request.resource.name}",
                description=f"Usable stock {usable} + deliveries within lead time {incoming_in_lead} is below "
                            f"projected demand during the {lead}-day lead time ({rate * lead:.0f}).",
            ))
        if rate > 0 and usable > rate * 90:
            alerts.append(AlertProposal(
                alert_type=AlertType.EXCESS_STOCK,
                severity=AlertSeverity.LOW,
                resource_id=request.resource.resource_id,
                location_id=request.location.location_id,
                title=f"[SIMULATED] Excess stock of {request.resource.name}",
                description=f"Usable stock {usable} covers more than 90 days of projected demand.",
            ))

        return OptimizationResponse(
            request_id=request.request_id,
            recommendations=recs,
            alerts=alerts,
            model=MOCK_OPTIMIZER_MODEL,
            generated_at=datetime.now(timezone.utc),
            metadata={"note": "SIMULATED: fixed rules, not an optimization model"},
        )


    # ------------------------------------------------------------------ v2

    def _optimize_v2(self, request: OptimizationRequest) -> OptimizationResponse:
        """SIMULATED v2 plan: fixed rules over the daily forecast, policy and donor forecasts. Shape matches the
        contract (PURCHASE without supplier, transfer batches, risks, warnings); the numbers are not a model's."""
        res, loc = request.resource, request.location
        warnings: list[str] = ["SIMULATED: fixed rules, not the ML optimizer."]
        skipped: list[dict] = []
        policy, lead = request.planning_policy, request.inventory.lead_time_days

        def respond(recs, alerts, **meta) -> OptimizationResponse:
            return OptimizationResponse(
                schema_version=SCHEMA_V2, request_id=request.request_id, recommendations=recs, alerts=alerts,
                model=MOCK_OPTIMIZER_V2_MODEL, generated_at=datetime.now(timezone.utc),
                metadata=OptimizationMetadataV2(warnings=warnings, skipped_locations=skipped, **meta).model_dump(
                    mode="json"),
            )

        if policy is None or lead is None:
            warnings.append("No complete planning policy (criticality, minimum stock, coverage, lead time): "
                            "no purchase or transfer plan.")
            return respond([], [])

        daily = request.forecast.daily_forecast or [_daily_rate_from_points(request.forecast.points)] * 30
        cover = min(lead + policy.coverage_days, len(daily))
        start = request.as_of_date + timedelta(days=1)
        end = request.as_of_date + timedelta(days=cover)
        cal = request.forecast.calibration
        safety = cal.safety_stock if cal else float(policy.minimum_required_stock)

        def usable_batches(batches: list[BatchInfo] | None) -> list[BatchInfo]:
            return [b for b in batches or [] if b.expiry_date is None or b.expiry_date >= end]

        on_hand = (sum(b.available_quantity for b in usable_batches(request.batches)) if policy.tracks_expiry
                   else request.inventory.available_stock)
        arrivals = {d.expected_date: d.quantity for d in request.inventory.expected_deliveries
                    if not d.overdue and d.expected_date <= end}
        overdue = [d.delivery_id for d in request.inventory.expected_deliveries if d.overdue]
        if overdue:
            warnings.append(f"Overdue deliveries {overdue} are not counted as available.")

        def first_shortage(extra_by_day: dict) -> tuple[date | None, float]:
            stock, when, short = float(on_hand), None, 0.0
            for i in range(cover):
                day = start + timedelta(days=i)
                stock += arrivals.get(day, 0) + extra_by_day.get(day, 0) - daily[i]
                if stock < 0:
                    when = when or day
                    short += -stock
                    stock = 0.0
            return when, round(short, 1)

        demand = sum(daily[:cover])
        stockout, shortage = first_shortage({})
        initial_risk = {"stockout_date": stockout and stockout.isoformat(), "shortage_quantity": shortage,
                        "coverage_end": end.isoformat()}
        need = math.ceil(demand + safety - on_hand - sum(arrivals.values()))

        recs: list[RecommendationProposal] = []
        moved = 0
        if need > 0:
            for donor in sorted(request.other_locations, key=lambda o: o.available_stock, reverse=True):
                if donor.daily_forecast is None or donor.safety_stock is None:
                    skipped.append({"location_id": donor.location_id, "reason": "no forecast or safety stock"})
                    continue
                surplus = donor.available_stock - math.ceil(sum(donor.daily_forecast[:cover]) + donor.safety_stock)
                take = min(need - moved, surplus)
                if take < 1:
                    continue
                batches, left = [], take
                for b in sorted(usable_batches(donor.batches), key=lambda b: (b.expiry_date or date.max)):
                    q = min(left, b.available_quantity)
                    if q > 0:
                        batches.append({"batch_id": b.batch_id, "quantity": q})
                        left -= q
                if policy.tracks_expiry:
                    take -= left
                    if take < 1:
                        continue
                recs.append(RecommendationProposal(
                    recommendation_type=RecommendationType.TRANSFER, resource_id=res.resource_id,
                    destination_location_id=loc.location_id, source_location_id=donor.location_id,
                    suggested_quantity=take, safety_stock=math.ceil(safety), order_by=start,
                    reason=f"[SIMULATED] {donor.name or donor.location_id} keeps its own forecast need and safety "
                           f"stock after giving {take} {res.unit}.",
                    expected_impact={"batches": batches if policy.tracks_expiry else [], "donor_remains_safe": True},
                ))
                moved += take
                if moved >= need:
                    break
        to_buy = need - moved
        arrives = start + timedelta(days=lead - 1)
        if to_buy > 0:
            order_by = max(start, (stockout or end) - timedelta(days=lead))
            recs.append(RecommendationProposal(
                recommendation_type=RecommendationType.PURCHASE, resource_id=res.resource_id,
                destination_location_id=loc.location_id, supplier_id=None, suggested_quantity=to_buy,
                safety_stock=math.ceil(safety), order_by=order_by,
                reason=f"[SIMULATED] Forecast demand over {cover} days ({demand:.0f} {res.unit}) plus safety stock "
                       f"({safety:.0f}) exceeds usable stock ({on_hand}) and deliveries ({sum(arrivals.values())}).",
                expected_impact={"arrives_by": arrives.isoformat(), "planning_lead_time_days": lead},
            ))
        plan_extra = {request.as_of_date + timedelta(days=1): moved}
        if to_buy > 0:
            plan_extra[arrives] = plan_extra.get(arrives, 0) + to_buy
        final_stockout, final_shortage = first_shortage(plan_extra)
        final_risk = {"stockout_date": final_stockout and final_stockout.isoformat(),
                      "shortage_quantity": final_shortage}

        alerts: list[AlertProposal] = []
        if shortage > 0:
            alerts.append(AlertProposal(
                alert_type=AlertType.PREDICTED_SHORTAGE,
                severity=AlertSeverity.CRITICAL if policy.criticality == "CRITICAL" else AlertSeverity.HIGH,
                resource_id=res.resource_id, location_id=loc.location_id,
                title=f"[SIMULATED] Predicted shortage of {res.name} at {loc.name or loc.location_id}",
                description=f"Unmet demand of about {shortage:.0f} {res.unit} from {stockout} without action.",
            ))
            if final_shortage > 0:
                warnings.append(f"URGENT_REVIEW: even with this plan about {final_shortage:.0f} {res.unit} remain "
                                f"unmet from {final_stockout}; a regular purchase arrives too late.")
        elif on_hand + sum(arrivals.values()) - demand < safety:
            warnings.append("Stock is forecast to fall below the safety stock, without a shortage.")
        return respond(
            recs, alerts, initial_risk=initial_risk, final_risk=final_risk,
            expected_impact={"transferred": moved, "purchased": max(0, to_buy), "simulated": True},
            reorder_point=cal.reorder_point if cal else None,
        )
