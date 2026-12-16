import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings, resolve_revision, settings
from app.main import app


client = TestClient(app)


def test_health_check():
    response = client.get("/health")

    assert response.status_code == 200
    assert response.json()["status"] == "healthy"
    assert response.json()["service"] == "qa-intelligence-hub-api"
    assert response.json()["version"] == "0.1.0"
    assert "environment" in response.json()


# --- deployed revision (GET /health "revision") ------------------------------

FULL_SHA = "0123456789abcdef0123456789abcdef01234567"


@pytest.fixture
def revision_env(monkeypatch):
    """Clear both revision sources; tests set only what they need."""
    monkeypatch.setattr(settings, "app_revision", "")
    monkeypatch.setattr(settings, "vercel_git_commit_sha", "")
    return monkeypatch


def test_health_reports_vercel_commit_sha(revision_env):
    revision_env.setattr(settings, "vercel_git_commit_sha", FULL_SHA)
    body = client.get("/health").json()
    assert body["revision"] == FULL_SHA
    assert body["status"] == "healthy" and body["version"] == "0.1.0"


def test_app_revision_takes_precedence_over_vercel(revision_env):
    revision_env.setattr(settings, "app_revision", "ABCDEF1")
    revision_env.setattr(settings, "vercel_git_commit_sha", FULL_SHA)
    assert client.get("/health").json()["revision"] == "abcdef1"


@pytest.mark.parametrize(
    "value",
    [
        "not-a-sha",
        "abc12",
        "g123456",
        "0" * 41,
        "abcdef1; rm -rf /",
        "<script>abcdef1</script>",
    ],
)
def test_invalid_revision_is_reported_unknown(revision_env, value):
    revision_env.setattr(settings, "app_revision", value)
    assert client.get("/health").json()["revision"] == "unknown"


def test_missing_revision_is_reported_unknown(revision_env):
    assert client.get("/health").json()["revision"] == "unknown"


def test_readiness_includes_revision(revision_env):
    revision_env.setattr(settings, "vercel_git_commit_sha", FULL_SHA)
    response = client.get("/health/ready")
    assert response.json()["revision"] == FULL_SHA


def test_revision_settings_read_from_environment(monkeypatch):
    monkeypatch.setenv("APP_REVISION", "")
    monkeypatch.setenv("VERCEL_GIT_COMMIT_SHA", FULL_SHA)
    loaded = Settings()
    assert resolve_revision(loaded.app_revision, loaded.vercel_git_commit_sha) == FULL_SHA
