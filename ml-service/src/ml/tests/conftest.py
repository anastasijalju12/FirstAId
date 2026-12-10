import json
import sys
from datetime import date, timedelta
from pathlib import Path

import pytest

ML_DIR = Path(__file__).resolve().parents[1]
if str(ML_DIR) not in sys.path:  # modules are imported as in the service: from src/ml
    sys.path.insert(0, str(ML_DIR))

EXAMPLES = Path(__file__).parent / "contract_examples"


def example(name):
    return json.loads((EXAMPLES / f"{name}.json").read_text(encoding="utf-8"))


def fake_predict(history, prediction_length=30):
    """Deterministic stand-in for Chronos: the mean of the last 28 days, every day (no model needed)."""
    level = float(sum(history[-28:]) / 28)
    values = [level] * prediction_length
    return {"lower": [v * 0.8 for v in values], "forecast": values, "upper": [v * 1.2 for v in values]}


@pytest.fixture
def fake_model(monkeypatch):
    from decision_engine import calibration
    from forecasting import chronos_model

    monkeypatch.setattr(chronos_model, "predict_demand", fake_predict)
    monkeypatch.setattr(calibration, "predict_demand", fake_predict)


@pytest.fixture
def client():
    from fastapi.testclient import TestClient

    import main

    return TestClient(main.app)  # no lifespan: the model is not loaded for fake-model tests


def history(days, as_of, base=12.0):
    """`days` consecutive observations ending on as_of, with a weekly pattern and some noise."""
    start = as_of - timedelta(days=days - 1)
    return [
        {"date": (start + timedelta(days=i)).isoformat(),
         "quantity": float(max(0, round(base + 3 * ((i % 7) - 3) / 3 + ((i * 7919) % 5 - 2))))}
        for i in range(days)
    ]


def forecast_request_v2(days=210, policy=True):
    body = example("forecast_request")
    as_of = date.fromisoformat(body["as_of_date"])
    body["historical_observations"] = history(days, as_of)
    if not policy:
        body["planning_policy"] = None
        body["inventory"]["lead_time_days"] = None
    return body
