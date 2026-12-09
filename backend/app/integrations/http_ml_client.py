"""MLClient over HTTP: POST {ML_SERVICE_URL}/ml/forecast and /ml/optimize with the JSON contract."""

import httpx
from pydantic import ValidationError

from app.core.errors import MLIntegrationError
from app.integrations.ml_client import MLClient
from app.schemas.ml import ForecastRequest, ForecastResponse, OptimizationRequest, OptimizationResponse


class HttpMLClient(MLClient):
    is_simulated = False

    def __init__(self, base_url: str, timeout: float = 30.0, transport: httpx.AsyncBaseTransport | None = None):
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self._transport = transport  # injectable for tests

    async def _post(self, path: str, payload: dict) -> dict:
        try:
            async with httpx.AsyncClient(
                base_url=self.base_url, timeout=self.timeout, transport=self._transport
            ) as client:
                response = await client.post(path, json=payload)
        except httpx.HTTPError as exc:
            raise MLIntegrationError(f"ML service unreachable at {self.base_url}{path}: {exc}") from exc
        if response.status_code >= 400:
            raise MLIntegrationError(
                f"ML service returned HTTP {response.status_code} for {path}: {response.text[:500]}"
            )
        try:
            return response.json()
        except ValueError as exc:
            raise MLIntegrationError(f"ML service returned non-JSON body for {path}") from exc

    async def forecast(self, request: ForecastRequest) -> ForecastResponse:
        data = await self._post("/ml/forecast", request.model_dump(mode="json"))
        try:
            return ForecastResponse.model_validate(data)
        except ValidationError as exc:
            raise MLIntegrationError(f"Invalid forecast response from ML service: {exc}") from exc

    async def optimize(self, request: OptimizationRequest) -> OptimizationResponse:
        data = await self._post("/ml/optimize", request.model_dump(mode="json"))
        try:
            return OptimizationResponse.model_validate(data)
        except ValidationError as exc:
            raise MLIntegrationError(f"Invalid optimization response from ML service: {exc}") from exc
