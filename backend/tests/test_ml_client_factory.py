"""ML client selection, including phase 0: real forecasts over HTTP, optimization by the (marked) mock."""

from app.core.config import Settings
from app.integrations.http_ml_client import HttpMLClient
from app.integrations.ml_client import SplitMLClient, build_ml_client
from app.integrations.mock_ml_client import MockMLClient


def settings(**kw) -> Settings:
    return Settings(_env_file=None, database_url="postgresql+psycopg://x@localhost/x_test", **kw)


def test_real_ml_service_by_default(monkeypatch):
    for name in ("ML_CLIENT", "ML_SCHEMA_VERSION", "ML_SERVICE_URL", "ML_OPTIMIZE_CLIENT"):
        monkeypatch.delenv(name, raising=False)  # the test setup selects the mock explicitly
    s = settings()
    assert s.ml_schema_version == "2.0" and s.ml_service_url == "http://localhost:8001"
    assert isinstance(build_ml_client(s), HttpMLClient)


def test_mock_only_when_asked():
    assert isinstance(build_ml_client(settings(ml_client="mock")), MockMLClient)


def test_mock_refused_in_production_unless_allowed():
    import pytest

    with pytest.raises(ValueError, match="not allowed"):
        settings(ml_client="mock", app_env="production", jwt_secret="x" * 40)
    assert settings(ml_client="mock", app_env="production", jwt_secret="x" * 40,
                    allow_mock_ml_in_production=True).ml_client == "mock"


def test_http_for_both():
    client = build_ml_client(settings(ml_client="http", ml_service_url="http://ml:8001"))
    assert isinstance(client, HttpMLClient)


def test_phase0_split_marks_only_the_mock_part_simulated():
    client = build_ml_client(settings(ml_client="http", ml_service_url="http://ml:8001", ml_optimize_client="mock"))
    assert isinstance(client, SplitMLClient) and client.is_simulated is False
    assert isinstance(client.forecaster, HttpMLClient) and isinstance(client.optimizer, MockMLClient)
