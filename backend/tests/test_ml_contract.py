"""The ML contract: schema rules and the examples in docs/ML_CONTRACT.md."""

import json
import re
from pathlib import Path

import pytest
from pydantic import ValidationError

from app.core.config import Settings
from app.schemas.ml import (
    ForecastPoint,
    ForecastRequest,
    ForecastResponse,
    OptimizationRequest,
    OptimizationResponse,
    RecommendationProposal,
)

DOC = Path(__file__).resolve().parents[2] / "docs" / "ML_CONTRACT.md"


def doc_examples() -> list[dict]:
    return [json.loads(block) for block in re.findall(r"```json\n(.*?)```", DOC.read_text(encoding="utf-8"), re.S)]


def test_doc_examples_match_schemas():
    examples = doc_examples()
    assert len(examples) == 8
    fr, fresp, orq, oresp = examples[:4]
    ForecastRequest.model_validate(fr)
    ForecastResponse.model_validate(fresp)
    OptimizationRequest.model_validate(orq)
    parsed = OptimizationResponse.model_validate(oresp)
    assert {r.recommendation_type.value for r in parsed.recommendations} == {"PURCHASE", "TRANSFER"}


def _forecast_request(**overrides) -> dict:
    base = doc_examples()[0]
    base.update(overrides)
    return base


def test_forecast_request_rules():
    # unordered history
    bad = _forecast_request(historical_observations=[{"date": "2026-11-02", "quantity": 1},
                                                     {"date": "2026-11-01", "quantity": 1}])
    with pytest.raises(ValidationError, match="strictly increasing"):
        ForecastRequest.model_validate(bad)
    with pytest.raises(ValidationError):
        ForecastRequest.model_validate(_forecast_request(forecast_horizons=[7, 7]))
    with pytest.raises(ValidationError):
        ForecastRequest.model_validate(_forecast_request(forecast_horizons=[]))
    # category-level series: resource_id null is fine, but a series needs an identifier
    cat = _forecast_request(series={"resource_id": None, "category_code": "N02BE", "aggregation_level": "CATEGORY",
                                    "unit": "packages"})
    assert ForecastRequest.model_validate(cat).series.resource_id is None
    with pytest.raises(ValidationError):
        ForecastRequest.model_validate(_forecast_request(series={"resource_id": None, "category_code": None,
                                                                 "aggregation_level": "CATEGORY", "unit": "x"}))
    # empty history and missing context are allowed (missing != 0)
    minimal = _forecast_request(historical_observations=[], context={})
    req = ForecastRequest.model_validate(minimal)
    assert req.context.patient_count is None
    # unknown fields from a newer ML version are ignored
    ForecastRequest.model_validate(_forecast_request(future_field=1))


def test_forecast_point_bounds():
    ForecastPoint(horizon_days=7, predicted_quantity=10, lower_bound=None, upper_bound=None)
    with pytest.raises(ValidationError):
        ForecastPoint(horizon_days=7, predicted_quantity=10, lower_bound=11)
    with pytest.raises(ValidationError):
        ForecastPoint(horizon_days=7, predicted_quantity=10, upper_bound=9)
    with pytest.raises(ValidationError):
        ForecastPoint(horizon_days=7, predicted_quantity=-1)


def test_recommendation_proposal_type_rules():
    base = dict(resource_id=1, destination_location_id=1, suggested_quantity=5)
    RecommendationProposal(recommendation_type="PURCHASE", supplier_id=3, **base)
    RecommendationProposal(recommendation_type="TRANSFER", source_location_id=2, **base)
    # Without a supplier it parses (v2); whether that is allowed depends on schema_version (checked by the backend).
    RecommendationProposal(recommendation_type="PURCHASE", **base)
    for bad in (
        dict(recommendation_type="PURCHASE", supplier_id=3, source_location_id=2),
        dict(recommendation_type="TRANSFER", source_location_id=1),  # same location
        dict(recommendation_type="TRANSFER", source_location_id=2, supplier_id=3),
    ):
        with pytest.raises(ValidationError):
            RecommendationProposal(**base, **bad)
    with pytest.raises(ValidationError):
        RecommendationProposal(recommendation_type="PURCHASE", supplier_id=3, resource_id=1,
                               destination_location_id=1, suggested_quantity=0)


def test_ml_may_only_raise_ml_alert_types():
    resp = doc_examples()[3]
    resp["alerts"] = [{"alert_type": "EXPIRING_SOON", "severity": "LOW", "title": "x"}]
    with pytest.raises(ValidationError):
        OptimizationResponse.model_validate(resp)


def test_mock_is_refused_in_production():
    with pytest.raises(ValidationError, match="not allowed"):
        Settings(app_env="production", ml_client="mock", database_url="postgresql+psycopg://x@y/z")
    Settings(app_env="production", ml_client="mock", allow_mock_ml_in_production=True,
             database_url="postgresql+psycopg://x@y/z")
    with pytest.raises(ValidationError, match="ML_SERVICE_URL"):
        Settings(ml_client="http", ml_service_url=None, database_url="postgresql+psycopg://x@y/z")


def test_v2_doc_examples_pass_the_backend_checks():
    """The 2.0 examples are what the backend sends and accepts: same checks as on a live response."""
    from app.services import forecast_service, recommendation_service

    fr, fresp, orq, oresp = doc_examples()[4:]
    request = ForecastRequest.model_validate(fr)
    assert request.schema_version == "2.0" and request.planning_policy.criticality == "HIGH"
    meta = forecast_service._validate_response(request, ForecastResponse.model_validate(fresp))
    assert meta.calibration.safety_stock == 18 and len(meta.daily_forecast) == 30
    # A 1.0 request never carries the 2.0 fields.
    assert "planning_policy" not in ForecastRequest.model_validate(doc_examples()[0]).to_wire()

    opt = OptimizationRequest.model_validate(orq)
    assert opt.supplier_offers == [] and opt.forecast.calibration.reorder_point == 66.9
    assert opt.other_locations[1].daily_forecast is None  # donor without a forecast: the ML side skips it
    resp = OptimizationResponse.model_validate(oresp)
    for p in resp.recommendations:
        if p.recommendation_type.value == "TRANSFER":
            recommendation_service._validate_transfer_batches(opt, p)
        else:
            assert p.supplier_id is None
    v1_wire = OptimizationRequest.model_validate({**orq, "schema_version": "1.0"}).to_wire()
    assert "planning_policy" not in v1_wire and "daily_forecast" not in v1_wire["other_locations"][0]
