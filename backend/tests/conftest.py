"""Test setup: runs against TEST_DATABASE_URL (a separate PostgreSQL database that gets wiped).

PostgreSQL is required (row locks, NULLS NOT DISTINCT, triggers), so there is no SQLite fallback.
"""

import os
import secrets
from pathlib import Path

import pytest
from dotenv import dotenv_values

BACKEND_DIR = Path(__file__).resolve().parents[1]
_env = {**dotenv_values(BACKEND_DIR / ".env"), **os.environ}
TEST_DATABASE_URL = _env.get("TEST_DATABASE_URL")
if not TEST_DATABASE_URL:
    raise RuntimeError("Set TEST_DATABASE_URL (env or backend/.env) to a PostgreSQL database used only for tests")
if "test" not in TEST_DATABASE_URL.rsplit("/", 1)[-1]:
    raise RuntimeError("Refusing to run: the TEST_DATABASE_URL database name must contain 'test' (it is wiped)")

# Must happen before the app reads its settings.
os.environ["DATABASE_URL"] = TEST_DATABASE_URL
os.environ["APP_ENV"] = "test"
# Tests never call a real ML service: the mock (or a stub) explicitly, on contract 1.0 unless a test switches to 2.0.
os.environ["ML_CLIENT"] = "mock"
os.environ["ML_SCHEMA_VERSION"] = "1.0"
os.environ["DAILY_REFRESH_ENABLED"] = "false"  # tests drive the daily job directly
os.environ["JWT_SECRET"] = secrets.token_urlsafe(48)
os.environ["COOKIE_SECURE"] = "false"  # the test client talks plain http

from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import text  # noqa: E402

from app.core.config import get_settings  # noqa: E402
from app.core.database import Base, get_engine, get_sessionmaker  # noqa: E402

get_settings.cache_clear()


@pytest.fixture(scope="session", autouse=True)
def _migrate():
    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "migrations"))
    cfg.set_main_option("sqlalchemy.url", TEST_DATABASE_URL)
    command.downgrade(cfg, "base")
    command.upgrade(cfg, "head")
    yield
    get_engine().dispose()


@pytest.fixture(autouse=True)
def _clean_db():
    tables = ", ".join(t.name for t in reversed(Base.metadata.sorted_tables))
    with get_engine().begin() as conn:
        conn.execute(text(f"TRUNCATE {tables} RESTART IDENTITY CASCADE"))
    yield


@pytest.fixture
def db():
    session = get_sessionmaker()()
    try:
        yield session
    finally:
        session.rollback()
        session.close()


# Random per test session: no fixed credentials anywhere.
TEST_PASSWORD = secrets.token_urlsafe(16)
ADMIN_EMAIL = "admin@test.example"


@pytest.fixture(scope="session")
def _password_hash():
    from app.core.security import hash_password

    return hash_password(TEST_PASSWORD)


@pytest.fixture
def make_user(_password_hash):
    """Insert a user directly (fast: the password hash is computed once per session)."""
    from app.models import User
    from app.models.enums import UserRole

    def make(email: str, role: str = "ADMIN", location_id: int | None = None, full_name: str | None = None):
        with get_sessionmaker()() as s:
            u = User(email=email.lower(), full_name=full_name or email.split("@")[0], role=UserRole(role),
                     location_id=location_id, password_hash=_password_hash)
            s.add(u)
            s.commit()
            return {"id": u.id, "email": u.email, "role": role, "location_id": location_id}

    return make


def _login(c: TestClient, email: str, password: str = TEST_PASSWORD) -> TestClient:
    r = c.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert r.status_code == 200, r.text
    return c


@pytest.fixture
def anon_client():
    from app.main import app

    with TestClient(app) as c:
        yield c


@pytest.fixture
def login_as():
    """login_as(email) -> a new TestClient with that user's session cookie."""
    from app.main import app

    clients = []

    def make(email: str, password: str = TEST_PASSWORD) -> TestClient:
        c = TestClient(app)
        c.__enter__()
        clients.append(c)
        return _login(c, email, password)

    yield make
    for c in clients:
        c.__exit__(None, None, None)


@pytest.fixture
def admin(make_user):
    return make_user(ADMIN_EMAIL, "ADMIN", full_name="Test Admin")


@pytest.fixture
def client(admin):
    """The default test client: logged in as an admin."""
    from app.main import app

    with TestClient(app) as c:
        yield _login(c, admin["email"])


@pytest.fixture
def world(db):
    """Minimal master data: 1 organization, 3 locations, 1 supplier."""
    from app.models import Location, Organization, Supplier
    from app.models.enums import LocationType

    org = Organization(name="Test Hospital", organization_type="HOSPITAL")
    db.add(org)
    db.flush()
    central = Location(organization_id=org.id, name="Central", location_type=LocationType.CENTRAL_WAREHOUSE)
    ward = Location(organization_id=org.id, name="Ward A", location_type=LocationType.WARD)
    ward_b = Location(organization_id=org.id, name="Ward B", location_type=LocationType.WARD)
    supplier = Supplier(name="Test Supplier", tax_id="123")
    db.add_all([central, ward, ward_b, supplier])
    db.commit()
    return {"org": org.id, "central": central.id, "ward": ward.id, "ward_b": ward_b.id, "supplier": supplier.id}
