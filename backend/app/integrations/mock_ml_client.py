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
    Calibration,
    ForecastMetadataV2,
    SafetyStockDetails,
    ForecastPoint,
    ForecastRequest,
    ForecastResponse,
    ForecastSeriesEcho,
    ModelInfo,
    OptimizationRequest,
    OptimizationResponse,
    RecommendationProposal,
)

MOCK_FORECAST_MODEL = ModelInfo(name="MOCK_MODEL", version="1.0", is_simulated=True)
MOCK_OPTIMIZER_MODEL = ModelInfo(name="MOCK_OPTIMIZER", version="1.0", is_simulated=True)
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
            model=MOCK_FORECAST_MODEL,
            generated_at=datetime.now(timezone.utc),
            metadata=meta.model_dump(mode="json"),
        )

    async def optimize(self, request: OptimizationRequest) -> OptimizationResponse:
        as_of: date = request.as_of_date
        rate = _daily_rate_from_points(request.forecast.points)
        lead = request.inventory.lead_time_days
        if lead is None:
            lead = min((o.lead_time_days for o in request.supplier_offers), default=7)
        cover_days = lead + REVIEW_PERIOD_DAYS
        horizon_end = as_of + timedelta(days=cover_days)

        # Stock in batches that expire before they could be used does not count.
        if request.batches:
            usable = sum(b.available_quantity for b in request.batches
                         if b.expiry_date is None or b.expiry_date > horizon_end)
        else:
            usable = request.inventory.available_stock
        incoming = sum(d.quantity for d in request.inventory.expected_deliveries if d.expected_date <= horizon_end)
        incoming_in_lead = sum(
            d.quantity for d in request.inventory.expected_deliveries if d.expected_date <= as_of + timedelta(days=lead)
        )
        safety_stock = math.ceil(rate * 7 * 0.5)
        need = math.ceil(rate * cover_days + safety_stock - usable - incoming)
        days_until_stockout = (usable / rate) if rate > 0 else None
        order_by = as_of + timedelta(days=max(0, int(days_until_stockout or 0) - lead)) if rate > 0 else None

        recs: list[RecommendationProposal] = []
        if need > 0:
            donors = sorted(request.other_locations, key=lambda o: o.available_stock, reverse=True)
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
                               f"moving {qty} covers part of the projected gap.",
                        expected_impact={"covers_quantity": qty, "simulated": True},
                    ))
                    need -= qty
            if need > 0:
                candidates = [
                    o for o in request.supplier_offers
                    if o.available_quantity is None or o.available_quantity >= max(need, o.minimum_order_quantity)
                ]
                if candidates:
                    best = min(candidates, key=lambda o: (o.unit_price, o.lead_time_days))
                    qty = max(need, best.minimum_order_quantity)
                    recs.append(RecommendationProposal(
                        recommendation_type=RecommendationType.PURCHASE,
                        resource_id=request.resource.resource_id,
                        destination_location_id=request.location.location_id,
                        supplier_id=best.supplier_id,
                        suggested_quantity=qty,
                        safety_stock=safety_stock,
                        order_by=order_by,
                        reason=f"[SIMULATED] Projected demand over {cover_days} days "
                               f"({rate * cover_days:.0f} {request.resource.unit}) plus safety stock exceeds "
                               f"usable stock ({usable}) and incoming deliveries ({incoming}).",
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
