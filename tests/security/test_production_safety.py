import asyncio
import importlib
import json
from pathlib import Path

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, inspect
from starlette.requests import Request

from app.core.auth import get_current_domain_user
from app.core.config import settings
from app.core.production_safety import (
    HOSTED_RUNTIME_MARKERS,
    PUBLIC_READ_ONLY_POST_PATHS,
    ProductionSafetyMiddleware,
    is_production_runtime,
)
from app.main import app


@pytest.fixture
def production_mode(monkeypatch):
    monkeypatch.setattr(settings, "environment", "production")
    ProductionSafetyMiddleware.reset_rate_limits()
    yield
    ProductionSafetyMiddleware.reset_rate_limits()


def test_production_blocks_booking_and_payment_mutations(client, production_mode):
    booking = client.post("/bookings", json={})
    payment = client.post("/payments", json={})
    assert booking.status_code == 403
    assert payment.status_code == 403
    assert booking.json()["detail"] == "This operation is disabled in the public production demo."


def test_production_blocks_persistent_ai_and_qa_operations(client, production_mode):
    knowledge = client.post(
        "/ai/rag/knowledge",
        json={"document_id": "demo-doc", "text": "Synthetic test-only knowledge."},
    )
    observation = client.post("/qa/production/observations", json={})
    requirement = client.post(
        "/qa/requirements/analyze",
        json={"requirement": "Persisted requirement analysis should be disabled."},
    )
    assert knowledge.status_code == 403
    assert observation.status_code == 403
    assert requirement.status_code == 403


def test_sensitive_record_reads_are_not_public(client, production_mode):
    checks = [
        client.get("/healthcare/patients"),
        client.get("/healthcare/observations"),
        client.get("/fintech/accounts"),
        client.get("/ecommerce/orders"),
        client.get("/telecom/subscribers"),
        client.get("/qa/production/incidents"),
        client.get("/qa/runtime/metrics"),
    ]
    assert all(response.status_code == 404 for response in checks)
    assert all(response.json() == {"detail": "Not found"} for response in checks)


def test_public_synthetic_catalog_remains_available(client, production_mode):
    response = client.get("/healthcare/practitioners")
    assert response.status_code == 200
    assert response.json()


def test_public_read_only_ai_operation_remains_available(client, production_mode):
    response = client.post(
        "/ai/evaluate/groundedness",
        json={"answer": "A synthetic answer.", "context": "Synthetic context."},
    )
    assert response.status_code == 200


def test_cdr_rating_is_not_publicly_allowlisted_or_executable(client, production_mode):
    # The handler creates subscriber/CDR/balance records; anonymous demo tokens
    # must not turn this route into a persistent billing mutation.
    assert "/telecom/cdr/rate" not in PUBLIC_READ_ONLY_POST_PATHS
    response = client.post("/telecom/cdr/rate", json={})
    assert response.status_code == 403
    assert response.json()["detail"] == "This operation is disabled in the public production demo."


def test_production_domain_identity_cannot_be_forged_with_headers(production_mode):
    with pytest.raises(HTTPException) as exc:
        asyncio.run(
            # The dependency takes no X-User-Role / X-User-Id input at all
            # (roadmap P1-6), so a forged header cannot reach it.
            get_current_domain_user(credentials=None)
        )
    assert exc.value.status_code == 401


def test_production_disables_intentional_defect_injection(client, production_mode):
    response = client.get(
        "/search/flights?origin=ATH&destination=SKG",
        headers={"X-Simulate-Defect": "STALE_INVENTORY"},
    )
    assert response.status_code == 200
    assert all(row["available_seats"] != 999 for row in response.json())


def test_public_post_rate_limit_returns_429_and_retry_after(client, production_mode, monkeypatch):
    monkeypatch.setattr(ProductionSafetyMiddleware, "MAX_REQUESTS_PER_WINDOW", 2)
    payload = {"answer": "A synthetic answer.", "context": "Synthetic context."}
    first = client.post("/ai/evaluate/groundedness", json=payload)
    second = client.post("/ai/evaluate/groundedness", json=payload)
    third = client.post("/ai/evaluate/groundedness", json=payload)
    assert first.status_code == 200
    assert second.status_code == 200
    assert third.status_code == 429
    assert third.headers["Retry-After"] == "60"
    assert third.json() == {"detail": "Request limit exceeded. Please retry later."}


def test_cors_does_not_trust_arbitrary_vercel_subdomains(client, production_mode):
    response = client.options(
        "/health",
        headers={
            "Origin": "https://untrusted-preview.vercel.app",
            "Access-Control-Request-Method": "GET",
        },
    )
    assert "access-control-allow-origin" not in response.headers


def test_security_headers_are_set_on_public_responses(client, production_mode):
    response = client.get("/health")
    assert response.status_code == 200
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert response.headers["X-Frame-Options"] == "DENY"
    assert response.headers["Referrer-Policy"] == "no-referrer"


def test_vercel_preview_uses_production_safety_policy(monkeypatch):
    monkeypatch.setattr(settings, "environment", "development")
    monkeypatch.setenv("VERCEL_ENV", "preview")
    assert is_production_runtime()


def test_head_requests_do_not_probe_sensitive_records(client, production_mode):
    response = client.head("/healthcare/patients")
    assert response.status_code == 404


def test_openapi_routes_are_fully_classified_in_security_inventory():
    inventory_path = Path(__file__).resolve().parents[2] / "docs" / "SECURITY_ENDPOINT_INVENTORY.md"
    inventory = inventory_path.read_text(encoding="utf-8")
    methods = {"get", "post", "put", "patch", "delete"}
    for path, operations in app.openapi()["paths"].items():
        for method in methods.intersection(operations):
            marker = f"| {method.upper()} | `{path}` |"
            assert marker in inventory, f"Missing security classification: {method.upper()} {path}"


def test_public_post_allowlist_only_contains_documented_post_routes():
    paths = app.openapi()["paths"]
    assert PUBLIC_READ_ONLY_POST_PATHS
    for path in PUBLIC_READ_ONLY_POST_PATHS:
        assert path in paths and "post" in paths[path], f"Allowlist path is not a POST route: {path}"


def test_deployed_startup_skips_runtime_schema_ddl(monkeypatch, tmp_path):
    """Startup runs no DDL in Preview or Production (nor anywhere: Alembic owns the schema)."""
    app_module = importlib.import_module("app.main")
    monkeypatch.setattr(app_module, "is_production_runtime", lambda: True)
    empty = create_engine(f"sqlite:///{tmp_path / 'empty.db'}")
    monkeypatch.setattr(app_module, "engine", empty)

    async def start_and_stop():
        async with app_module.app.router.lifespan_context(app_module.app):
            pass

    asyncio.run(start_and_stop())
    assert inspect(empty).get_table_names() == []
    empty.dispose()


def test_anonymous_recruiter_can_start_demo_but_cannot_read_records(client, production_mode):
    session = client.post("/auth/demo-session")
    assert session.status_code == 200
    token = session.json()["access_token"]
    assert session.json()["user"]["role"] == "passenger"

    private_booking = client.get(
        "/bookings/1",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert private_booking.status_code == 404
    assert private_booking.json() == {"detail": "Not found"}


def test_bootstrap_failure_response_is_generic_and_non_cacheable():
    api_module = importlib.import_module("api.index")
    response = api_module._bootstrap_failure_response()
    body = json.loads(response.body)
    assert response.status_code == 503
    assert body == {
        "detail": "Service temporarily unavailable.",
        "error_code": "APP_INITIALIZATION_FAILED",
    }
    assert response.headers["Cache-Control"] == "no-store"
    assert "traceback" not in json.dumps(body).lower()
    assert "working directory" not in json.dumps(body).lower()


def test_health_reports_read_only_public_demo(client, production_mode):
    """The frontend uses this flag to show the read-only demo notice and disable write buttons."""
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json()["public_demo_read_only"] is True


def test_health_reports_writable_outside_production(client, monkeypatch):
    monkeypatch.setattr(settings, "environment", "development")
    monkeypatch.delenv("VERCEL_ENV", raising=False)
    assert client.get("/health").json()["public_demo_read_only"] is False


def test_frontend_maps_blocked_detail_to_friendly_message():
    """Keep the frontend's copy of the blocked-request message in sync with the backend."""
    api_source = (Path(__file__).resolve().parents[2] / "frontend" / "src" / "api.ts").read_text(encoding="utf-8")
    assert 'PUBLIC_DEMO_BLOCKED_DETAIL = "This operation is disabled in the public production demo."' in api_source


# --- in-process limiter pieces (also the fallback of app/core/rate_limit.py) ---------------


def test_public_post_budget_is_per_path(client, production_mode, monkeypatch):
    monkeypatch.setattr(ProductionSafetyMiddleware, "MAX_REQUESTS_PER_WINDOW", 1)
    payload = {"answer": "A synthetic answer.", "context": "Synthetic context."}
    assert client.post("/ai/evaluate/groundedness", json=payload).status_code == 200
    assert client.post("/ai/evaluate/groundedness", json=payload).status_code == 429
    # Another allowlisted path has its own budget (the body is invalid: 422, not 429).
    assert client.post("/fintech/exchange/calculate", json={}).status_code == 422


def _request(client_addr):
    return Request({"type": "http", "method": "POST", "path": "/ai/rca", "headers": [], "client": client_addr})


def test_rate_limited_keys_by_client_ip_and_path(production_mode, monkeypatch):
    monkeypatch.setattr(ProductionSafetyMiddleware, "MAX_REQUESTS_PER_WINDOW", 1)
    first = _request(("203.0.113.1", 1000))
    other = _request(("203.0.113.2", 1000))
    assert ProductionSafetyMiddleware._rate_limited(first, "/ai/rca") is False
    assert ProductionSafetyMiddleware._rate_limited(first, "/ai/rca") is True
    assert ProductionSafetyMiddleware._rate_limited(other, "/ai/rca") is False  # own budget
    assert ProductionSafetyMiddleware._rate_limited(first, "/ai/rag/query") is False  # own path
    assert set(ProductionSafetyMiddleware._windows) >= {
        "203.0.113.1:/ai/rca",
        "203.0.113.2:/ai/rca",
        "203.0.113.1:/ai/rag/query",
    }


def test_rate_limited_without_client_address_uses_unknown_key(production_mode, monkeypatch):
    monkeypatch.setattr(ProductionSafetyMiddleware, "MAX_REQUESTS_PER_WINDOW", 1)
    assert ProductionSafetyMiddleware._rate_limited(_request(None), "/ai/rca") is False
    assert ProductionSafetyMiddleware._rate_limited(_request(None), "/ai/rca") is True
    assert "unknown:/ai/rca" in ProductionSafetyMiddleware._windows


def test_in_process_hit_counts_up_to_the_limit_then_returns_seconds_left(production_mode):
    hit = ProductionSafetyMiddleware.in_process_hit
    assert hit("k", 2, 60.0, now=0.0) is None
    assert hit("k", 2, 60.0, now=30.0) is None
    # Third within the window: wait until the OLDEST hit (t=0) leaves: 60 - 40 = 20 s.
    assert hit("k", 2, 60.0, now=40.0) == 20
    # The refused hit was not counted.
    assert list(ProductionSafetyMiddleware._windows["k"]) == [0.0, 30.0]


def test_in_process_hit_uses_the_injected_clock(production_mode):
    hit = ProductionSafetyMiddleware.in_process_hit
    assert hit("clock", 1, 60.0, now=0.0) is None
    assert hit("clock", 1, 60.0, now=10.0) == 50


def test_in_process_hit_frees_the_slot_exactly_at_the_window_end(production_mode):
    hit = ProductionSafetyMiddleware.in_process_hit
    assert hit("edge", 1, 60.0, now=0.0) is None
    assert hit("edge", 1, 60.0, now=59.0) == 1
    assert hit("edge", 1, 60.0, now=60.0) is None  # age == window: no longer counted


def test_in_process_hit_retry_after_is_at_least_one_second(production_mode):
    hit = ProductionSafetyMiddleware.in_process_hit
    assert hit("min", 1, 60.0, now=0.0) is None
    assert hit("min", 1, 60.0, now=59.5) == 1  # 0.5 s left rounds up to 1, never 0
    assert hit("min", 1, 60.0, now=59.999) == 1


def test_in_process_hit_without_clock_uses_monotonic(production_mode, monkeypatch):
    monkeypatch.setattr("app.core.production_safety.time.monotonic", lambda: 1000.0)
    hit = ProductionSafetyMiddleware.in_process_hit
    assert hit("mono", 1, 60.0) is None
    assert list(ProductionSafetyMiddleware._windows["mono"]) == [1000.0]
    assert hit("mono", 1, 60.0) == 60


def test_reset_hook_runs_on_reset_and_registers_once():
    calls = []

    def hook():
        calls.append(1)

    try:
        ProductionSafetyMiddleware.register_reset_hook(hook)
        ProductionSafetyMiddleware.register_reset_hook(hook)
        assert ProductionSafetyMiddleware._reset_hooks.count(hook) == 1
        ProductionSafetyMiddleware.reset_rate_limits()
        assert calls == [1]
    finally:
        ProductionSafetyMiddleware._reset_hooks.remove(hook)


def test_reset_clears_in_process_windows():
    ProductionSafetyMiddleware.in_process_hit("reset-me", 1, 60.0, now=0.0)
    ProductionSafetyMiddleware.reset_rate_limits()
    assert "reset-me" not in ProductionSafetyMiddleware._windows


def test_app_env_development_keeps_development_policy(monkeypatch):
    monkeypatch.setattr(settings, "environment", "development")
    for name in ("VERCEL", "VERCEL_ENV", *HOSTED_RUNTIME_MARKERS):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("APP_ENV", "dev")
    assert is_production_runtime() is False
    monkeypatch.setenv("APP_ENV", "staging")
    assert is_production_runtime() is True
