import time
from contextlib import asynccontextmanager
from datetime import datetime, timezone, timedelta
from typing import Annotated, Union

from fastapi import FastAPI, HTTPException
from fastapi.responses import JSONResponse
from pydantic import Field

from schemas import ForecastRequest
from forecasting import chronos_model
from forecasting.chronos_model import predict_demand
from contract.errors import ContractError
from contract.forecast_v2 import forecast_v2
from contract.optimize_v2 import optimize_v2
from contract.schemas_v2 import ForecastRequestV2, OptimizationRequestV2


_state = {"ready": False, "model_load_seconds": None}


@asynccontextmanager
async def lifespan(_app):
    # Model se ucitava pri pokretanju, ne pri prvom zahtevu.
    started = time.perf_counter()
    chronos_model.load_model()
    _state.update(ready=True, model_load_seconds=round(time.perf_counter() - started, 2))
    yield


app = FastAPI(title="MediSight ML Service", lifespan=lifespan)


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/ready")
def ready():
    """200 once the model is loaded (for container health checks), 503 before."""
    if not _state["ready"]:
        return JSONResponse({"status": "loading"}, status_code=503)
    return {"status": "ready", "model_load_seconds": _state["model_load_seconds"]}


AnyForecastRequest = Annotated[
    Union[ForecastRequest, ForecastRequestV2],
    Field(discriminator="schema_version")
]


@app.post("/ml/forecast")
def forecast_endpoint(request: AnyForecastRequest):
    """schema_version 1.0 (unchanged) or 2.0 (see contract/forecast_v2.py)."""
    if request.schema_version == "2.0":
        try:
            return forecast_v2(request)
        except ContractError as error:
            raise HTTPException(status_code=422, detail=str(error))
    return forecast(request)


@app.post("/ml/optimize")
def optimize_endpoint(request: OptimizationRequestV2):
    """schema_version 2.0 only (see contract/optimize_v2.py)."""
    try:
        return optimize_v2(request)
    except ContractError as error:
        raise HTTPException(status_code=422, detail=str(error))


def forecast(request: ForecastRequest):

    # 1. Validacija istorijskih podataka
    observations = request.historical_observations

    if len(observations) < 28:
        raise HTTPException(
            status_code=422,
            detail="At least 28 daily observations required."
        )

    for previous, current in zip(
        observations, observations[1:]
    ):
        if current.date - previous.date != timedelta(days=1):
            raise HTTPException(
                status_code=422,
                detail="Observations must be consecutive daily records."
            )

    # 2. Izdvajanje istorijske potrosnje
    history = [
        observation.quantity
        for observation in observations
    ]

    # 3. Odredjivanje horizonta predikcije
    horizons = request.forecast_horizons

    if any(h <= 0 or h > 30 for h in horizons):
        raise HTTPException(
            status_code=422,
            detail="Forecast horizons must be between 1 and 30 days."
        )

    if len(set(horizons)) != len(horizons):
        raise HTTPException(
            status_code=422,
            detail="Forecast horizons must be unique."
        )

    # 4. Pozivanje ML modela
    try:
        predictions = predict_demand(
            history,
            prediction_length=max(horizons)
        )
    except ValueError as error:
        raise HTTPException(
            status_code=422,
            detail=str(error)
        )

    daily_forecast = predictions["forecast"]

    # 5. Kumulativna predikcija
    forecast_points = []

    for horizon in horizons:
        forecast_points.append({
            "horizon_days": horizon,
            "predicted_quantity": round(
                sum(daily_forecast[:horizon]), 2
            ),
            "lower_bound": None,
            "upper_bound": None
        })

    # 6. Formiranje izlaznog JSON-a
    return {
        "schema_version": "1.0",
        "request_id": request.request_id,

        "series": {
            "resource_id": request.series.resource_id,
            "category_code": request.series.category_code,
            "aggregation_level":
                request.series.aggregation_level
        },

        "forecast": forecast_points,

        "model": {
            "name": "amazon/chronos-bolt-tiny",
            "version": "1.0",
            "is_simulated": False
        },

        "generated_at": datetime.now(
            timezone.utc
        ).isoformat(),

        "metadata": {
            "daily_forecast": daily_forecast,
            "daily_lower": predictions["lower"],
            "daily_upper": predictions["upper"]
        }
    }
