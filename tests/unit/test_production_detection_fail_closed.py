"""Roadmap P1-6: production detection fails closed.

A deployed instance that lacks the expected env markers must get the
production policy (no X-User-Role demo identity, read-only public demo edge,
JWT_SECRET check), not the development one.
"""

import hashlib
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.core import auth, production_safety
from app.core.config import settings
from app.core.production_safety import HOSTED_RUNTIME_MARKERS, is_production_runtime
from app.main import app
from tests.conftest import auth_headers

REPO_ROOT = Path(__file__).resolve().parents[2]
_ALL_SIGNALS = ("APP_ENV", "VERCEL", "VERCEL_ENV", *HOSTED_RUNTIME_MARKERS)
_STRONG_SECRET = "s" * 40


@pytest.fixture
def clean_env(monkeypatch):
    """Explicit local development, with every deployment signal removed."""
    for name in _ALL_SIGNALS:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(settings, "environment", "development")
    return monkeypatch


@pytest.mark.parametrize("value", ["development", "dev", "local", "test", "testing", "ci", " Development "])
def test_explicit_development_values_are_not_production(clean_env, value):
    clean_env.setattr(settings, "environment", value)
    assert is_production_runtime() is False


@pytest.mark.parametrize("value", ["production", "prod", "staging", "prd", "qa", "preview"])
def test_unknown_or_production_environment_is_production(clean_env, value):
    clean_env.setattr(settings, "environment", value)
    assert is_production_runtime() is True


@pytest.mark.parametrize("value", ["production", "staging", "anything"])
def test_app_env_outside_development_is_production(clean_env, value):
    clean_env.setenv("APP_ENV", value)
    assert is_production_runtime() is True


def test_app_env_development_keeps_local_mode(clean_env):
    clean_env.setenv("APP_ENV", "development")
    assert is_production_runtime() is False


@pytest.mark.parametrize(
    "vercel_vars",
    [
        {"VERCEL": "1"},  # Vercel deploy whose VERCEL_ENV is missing
        {"VERCEL": "1", "VERCEL_ENV": "production"},
        {"VERCEL": "1", "VERCEL_ENV": "preview"},
        {"VERCEL_ENV": "production"},
        {"VERCEL_ENV": "unexpected-value"},
    ],
)
def test_misconfigured_vercel_deploy_is_production(clean_env, vercel_vars):
    """ENVIRONMENT unset (settings default "development") must not open a Vercel deploy."""
    for name, value in vercel_vars.items():
        clean_env.setenv(name, value)
    assert is_production_runtime() is True


def test_vercel_production_wins_over_explicit_development(clean_env):
    clean_env.setenv("VERCEL", "1")
    clean_env.setenv("VERCEL_ENV", "production")
    clean_env.setenv("APP_ENV", "development")
    assert is_production_runtime() is True


def test_vercel_dev_is_local(clean_env):
    clean_env.setenv("VERCEL", "1")
    clean_env.setenv("VERCEL_ENV", "development")
    assert is_production_runtime() is False


@pytest.mark.parametrize("marker", HOSTED_RUNTIME_MARKERS)
def test_hosting_platform_marker_is_production(clean_env, marker):
    clean_env.setenv(marker, "some-service")
    assert is_production_runtime() is True


@pytest.mark.parametrize(
    "marker",
    ["AWS_LAMBDA_FUNCTION_NAME", "WEBSITE_SITE_NAME", "CONTAINER_APP_NAME"],
    ids=["lambda", "app-service", "aca"],
)
def test_lambda_and_azure_hosts_are_production(clean_env, marker):
    clean_env.delenv(marker, raising=False)
    assert is_production_runtime() is False
    clean_env.setenv(marker, "some-service")
    assert is_production_runtime() is True


def _without_the_edge_policy(monkeypatch) -> TestClient:
    """The route's own check alone: the middleware is told this is development."""
    monkeypatch.setattr(production_safety, "is_production_runtime", lambda: False)
    return TestClient(app)


@pytest.mark.parametrize(
    "signal", [{"environment": "prodution"}, {"VERCEL": "1"}, {"K_SERVICE": "api"}], ids=["typo", "vercel", "cloud-run"]
)
def test_routes_follow_the_shared_production_check(clean_env, signal):
    """The four routes with a check of their own refuse on every production signal."""
    for name, value in signal.items():
        if name == "environment":
            clean_env.setattr(settings, name, value)
        else:
            clean_env.setenv(name, value)
    client = _without_the_edge_policy(clean_env)
    staff = auth_headers("qa@qahub.io")

    login = {"email": "qa@qahub.io", "password": "qa123"}
    booking = {"flight_id": 1, "passenger_name": "Route Check", "passenger_email": "route@example.com", "seats": 1}
    answers = {
        "demo-users": client.get("/auth/demo-users").status_code,
        "login": client.post("/auth/login", json=login).status_code,
        "bookings": client.post("/bookings", headers=staff, json=booking).status_code,
        "payments": client.post("/payments", headers=staff, json={"booking_id": 1, "method": "CASH"}).status_code,
    }
    assert answers == {"demo-users": 404, "login": 403, "bookings": 403, "payments": 403}


def test_misconfigured_vercel_ignores_role_header_and_blocks_writes(clean_env):
    clean_env.setenv("VERCEL", "1")
    client = TestClient(app)

    anonymous_read = client.get("/fintech/accounts", headers={"X-User-Role": "admin"})
    assert anonymous_read.status_code in {401, 404}

    write = client.post("/telecom/reset")
    assert write.status_code == 403
    assert write.json()["detail"] == "This operation is disabled in the public production demo."


def test_local_development_still_allows_demo_identity(clean_env):
    response = TestClient(app).get("/health")
    assert response.json()["public_demo_read_only"] is False


def test_jwt_secret_check_runs_on_misconfigured_vercel(clean_env):
    clean_env.setenv("VERCEL", "1")
    clean_env.setenv("JWT_SECRET", "")
    with pytest.raises(RuntimeError, match="JWT_SECRET"):
        auth._jwt_secret()


@pytest.mark.parametrize("secret", ["too-short", "change-me", "replace-with-at-least-32-random-characters"])
def test_jwt_secret_rejects_weak_or_placeholder_values_in_production(clean_env, secret):
    clean_env.setenv("VERCEL_ENV", "production")
    clean_env.setenv("JWT_SECRET", secret)
    with pytest.raises(RuntimeError, match="JWT_SECRET"):
        auth._jwt_secret()


def test_jwt_secret_accepts_strong_value_in_production(clean_env):
    clean_env.setenv("VERCEL_ENV", "production")
    clean_env.setenv("JWT_SECRET", _STRONG_SECRET)
    assert auth._jwt_secret() == _STRONG_SECRET


def test_jwt_secret_has_local_fallback_in_development(clean_env):
    clean_env.setenv("JWT_SECRET", "")
    assert len(auth._jwt_secret()) >= 32


def test_backend_image_defaults_to_production():
    dockerfile = (REPO_ROOT / "docker" / "backend.Dockerfile").read_text(encoding="utf-8")
    assert "ENV ENVIRONMENT=production" in dockerfile


def test_local_compose_declares_development_and_binds_loopback():
    # Plain-text checks: CI's backend job has no PyYAML, and a skip would count
    # against the release gate.
    portfolio = (REPO_ROOT / "docker" / "compose.portfolio.yaml").read_text(encoding="utf-8")
    assert re.search(r"^\s*ENVIRONMENT:\s*[\"']?development[\"']?\s*$", portfolio, re.M)
    for path in ("compose.portfolio.yaml", "compose.yaml"):
        text = (REPO_ROOT / "docker" / path).read_text(encoding="utf-8")
        blocks = re.findall(r"^(\s*)ports:\s*\n((?:\1\s+-[^\n]*\n)+)", text, re.M)
        assert blocks, f"{path} publishes no ports"
        for _, block in blocks:
            for port in re.findall(r"-\s*[\"']?([^\"'\s]+)", block):
                assert port.startswith("127.0.0.1:"), f"{path} publishes {port} on all interfaces"


def test_jwt_secret_rejects_a_previously_leaked_value_in_production(clean_env):
    # Synthetic stand-in: the real leaked values are stored only as digests.
    leaked = "leaked-" + "x" * 40
    clean_env.setattr(auth, "_LEAKED_JWT_SECRET_SHA256", frozenset({hashlib.sha256(leaked.encode()).hexdigest()}))
    clean_env.setenv("VERCEL_ENV", "production")
    clean_env.setenv("JWT_SECRET", leaked)
    with pytest.raises(RuntimeError, match="previously leaked"):
        auth._jwt_secret()


def test_leaked_jwt_secret_list_holds_only_sha256_digests():
    assert auth._LEAKED_JWT_SECRET_SHA256
    assert all(re.fullmatch(r"[0-9a-f]{64}", digest) for digest in auth._LEAKED_JWT_SECRET_SHA256)
    assert not auth._is_leaked_jwt_secret(_STRONG_SECRET)
