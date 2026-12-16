import asyncio
import importlib
import json
from pathlib import Path

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, inspect

from app.core.auth import get_current_domain_user
from app.core.config import settings
from app.core.production_safety import (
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
