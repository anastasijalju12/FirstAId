"""ML client selection, including phase 0: real forecasts over HTTP, optimization by the (marked) mock."""

from app.core.config import Settings
from app.integrations.http_ml_client import HttpMLClient
from app.integrations.ml_client import SplitMLClient, build_ml_client
from app.integrations.mock_ml_client import MockMLClient


def settings(**kw) -> Settings:
    return Settings(_env_file=None, database_url="postgresql+psycopg://x@localhost/x_test", **kw)


def test_mock_by_default():
    assert isinstance(build_ml_client(settings()), MockMLClient)


def test_http_for_both():
    client = build_ml_client(settings(ml_client="http", ml_service_url="http://ml:8001"))
    assert isinstance(client, HttpMLClient)


def test_phase0_split_marks_only_the_mock_part_simulated():
    client = build_ml_client(settings(ml_client="http", ml_service_url="http://ml:8001", ml_optimize_client="mock"))
    assert isinstance(client, SplitMLClient) and client.is_simulated is False
    assert isinstance(client.forecaster, HttpMLClient) and isinstance(client.optimizer, MockMLClient)
