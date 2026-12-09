"""ML component interface. Business logic depends only on MLClient, never on an implementation.

Implementations:
  - MockMLClient  (mock_ml_client.py): simulated output for development/demo, flagged is_simulated.
  - HttpMLClient  (http_ml_client.py): calls person 2's service at ML_SERVICE_URL.
Selected by the ML_CLIENT setting; switching needs no change to endpoints or services.
"""

from abc import ABC, abstractmethod

from fastapi import Depends

from app.core.config import Settings, get_settings
from app.schemas.ml import ForecastRequest, ForecastResponse, OptimizationRequest, OptimizationResponse


class MLClient(ABC):
    #: True when results are simulated and must never be shown as real predictions.
    is_simulated: bool = False

    @abstractmethod
    async def forecast(self, request: ForecastRequest) -> ForecastResponse:
        """Predict future consumption for one series."""

    @abstractmethod
    async def optimize(self, request: OptimizationRequest) -> OptimizationResponse:
        """Propose purchase/transfer recommendations (and optional risk alerts). Must not change any state."""


def build_ml_client(settings: Settings) -> MLClient:
    if settings.ml_client == "http":
        from app.integrations.http_ml_client import HttpMLClient

        return HttpMLClient(base_url=settings.ml_service_url, timeout=settings.ml_timeout_seconds)
    from app.integrations.mock_ml_client import MockMLClient

    return MockMLClient()


def get_ml_client(settings: Settings = Depends(get_settings)) -> MLClient:
    """FastAPI dependency (overridable in tests)."""
    return build_ml_client(settings)
