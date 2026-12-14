"""Liveness vs readiness probe contract (/health, /health/ready).

Readiness must reflect the real database: a probe that returns "healthy"
while the database is down hides outages from deploy checks.
"""
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError

from app.core.config import settings
from app.db.database import engine_connect_args, get_db
from app.main import app


def _postgres_bind():
    return SimpleNamespace(dialect=SimpleNamespace(name="postgresql"))


class _BrokenSession:
    """Stands in for a PostgreSQL Session whose database connection is lost."""

    def get_bind(self):
        return _postgres_bind()

    def execute(self, *args, **kwargs):
        raise OperationalError(
            "SELECT 1", {}, Exception("could not connect to server at db.internal:5432")
        )

    def close(self):
        pass


class _RecordingPostgresSession:
    """Records statements so the readiness timeout can be asserted."""

    def __init__(self):
        self.statements = []

    def get_bind(self):
        return _postgres_bind()

    def execute(self, statement, params=None):
        self.statements.append((str(statement), params))
        return SimpleNamespace(scalar_one=lambda: 1)

    def close(self):
        pass


@pytest.fixture
def database_down():
    previous = app.dependency_overrides.get(get_db)

    def _broken_db():
        yield _BrokenSession()

    app.dependency_overrides[get_db] = _broken_db
    yield
    if previous is None:
        app.dependency_overrides.pop(get_db, None)
    else:
        app.dependency_overrides[get_db] = previous


def test_readiness_reports_database_up(client: TestClient):
    response = client.get("/health/ready")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ready"
    assert body["service"] == "qa-intelligence-hub-api"
    assert body["checks"]["database"]["status"] == "up"
    assert body["checks"]["database"]["latency_ms"] >= 0
    assert body["checks"]["database"]["error"] is None
    assert response.headers["Cache-Control"] == "no-store"


def test_readiness_returns_503_when_database_is_down(client: TestClient, database_down):
    response = client.get("/health/ready")

    assert response.status_code == 503
    body = response.json()
    assert body["status"] == "not_ready"
    assert body["checks"]["database"]["status"] == "down"
    assert body["checks"]["database"]["error"] == "unavailable"


def test_readiness_failure_does_not_leak_connection_details(client: TestClient, database_down):
    text = client.get("/health/ready").text

    assert "db.internal" not in text
    assert "5432" not in text
    assert "OperationalError" not in text


def test_readiness_failure_is_logged_without_details(client: TestClient, database_down, caplog):
    with caplog.at_level("ERROR", logger="app.routers.health"):
        client.get("/health/ready")

    assert "Readiness database check failed: OperationalError" in caplog.text
    assert "db.internal" not in caplog.text


def test_liveness_stays_healthy_when_database_is_down(client: TestClient, database_down):
    response = client.get("/health")

    assert response.status_code == 200
    assert response.json()["status"] == "healthy"


def test_readiness_is_public_in_production_mode(client: TestClient, monkeypatch):
    monkeypatch.setenv("VERCEL_ENV", "production")

    response = client.get("/health/ready")

    assert response.status_code == 200
    assert response.headers["X-Content-Type-Options"] == "nosniff"


def test_readiness_is_declared_in_openapi(client: TestClient):
    paths = client.get("/openapi.json").json()["paths"]

    assert "/health/ready" in paths
    assert "503" in paths["/health/ready"]["get"]["responses"]


def test_readiness_sets_statement_timeout_on_postgres(client: TestClient):
    session = _RecordingPostgresSession()

    def _db():
        yield session

    previous = app.dependency_overrides.get(get_db)
    app.dependency_overrides[get_db] = _db
    try:
        response = client.get("/health/ready")
    finally:
        if previous is None:
            app.dependency_overrides.pop(get_db, None)
        else:
            app.dependency_overrides[get_db] = previous

    assert response.status_code == 200
    first_sql, first_params = session.statements[0]
    assert "set_config('statement_timeout'" in first_sql
    assert first_params == {"timeout": f"{settings.health_db_statement_timeout_ms}ms"}
    assert session.statements[1][0] == "SELECT 1"


def test_postgres_engine_gets_bounded_connect_timeout():
    assert engine_connect_args("postgresql+psycopg://u@localhost/db") == {
        "connect_timeout": settings.db_connect_timeout_seconds
    }
    assert engine_connect_args("sqlite:///./x.db") == {}
