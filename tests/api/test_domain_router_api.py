"""Domain routing is authenticated, non-persistent planning intent only."""

from dataclasses import asdict
import json

import pytest
from fastapi.testclient import TestClient

from app.core.config import settings
from app.core.production_safety import ProductionSafetyMiddleware
from app.db.database import get_db
from app.main import app
from tests.conftest import auth_headers

SUGGEST = "/qa/requirements/route/suggest"
LOCK = "/qa/requirements/route/lock"
TEXT = "Cancel a PNR after flight ticket issuance and reprice the itinerary."


@pytest.fixture
def routing_client(monkeypatch):
    monkeypatch.setattr(settings, "environment", "production")
    ProductionSafetyMiddleware.reset_rate_limits()

    def unavailable_db():
        # The pre-existing shared rate limiter can fall back on an unavailable
        # store. A route using the database itself would fail this test.
        raise RuntimeError("Synthetic unavailable database")
        yield  # pragma: no cover; generator dependency contract

    old = app.dependency_overrides.get(get_db)
    app.dependency_overrides[get_db] = unavailable_db
    try:
        # No lifespan (no production DB startup); retain real middleware/routes.
        yield TestClient(app)
    finally:
        if old is None:
            app.dependency_overrides.pop(get_db, None)
        else:
            app.dependency_overrides[get_db] = old
        ProductionSafetyMiddleware.reset_rate_limits()


def test_route_suggest_and_lock_match_pure_core(routing_client):
    response = routing_client.post("/qa/requirements/route/suggest", json={"requirement": TEXT}, headers=auth_headers())
    assert response.status_code == 200
    from delivery.domain_router import lock_routing, suggest_domains

    expected = suggest_domains(TEXT)
    assert response.json() == json.loads(json.dumps(asdict(expected)))
    assert expected.primary_domain == "airline"
    payload = {
        "requirement": TEXT,
        "suggestion_digest": expected.digest,
        "primary_domain": "airline",
        "secondary_domains": [],
        "override": False,
    }
    response = routing_client.post("/qa/requirements/route/lock", json=payload, headers=auth_headers())
    assert response.status_code == 200
    expected_lock = lock_routing(TEXT, expected.digest, primary_domain="airline", secondary_domains=(), override=False)
    assert response.json() == json.loads(json.dumps(asdict(expected_lock)))
    assert routing_client.post(LOCK, json=payload, headers=auth_headers()).json() == response.json()


def test_route_lock_stale_or_override_requires_explicit_intent(routing_client):
    suggestion = routing_client.post(SUGGEST, json={"requirement": TEXT}, headers=auth_headers()).json()
    payload = {
        "requirement": TEXT,
        "suggestion_digest": suggestion["digest"],
        "primary_domain": "telecom",
        "secondary_domains": [],
        "override": False,
    }
    assert routing_client.post(LOCK, json=payload, headers=auth_headers()).status_code == 422
    payload["override"] = True
    decision = routing_client.post(LOCK, json=payload, headers=auth_headers())
    assert decision.status_code == 200
    assert decision.json()["primary_domain"] == "telecom"
    assert decision.json()["decision_type"] == "override"
    payload["requirement"] += " Change the booking."
    assert routing_client.post(LOCK, json=payload, headers=auth_headers()).status_code == 422


@pytest.mark.parametrize(
    "path,payload",
    [
        (SUGGEST, {"requirement": TEXT}),
        (
            LOCK,
            {
                "requirement": TEXT,
                "suggestion_digest": "a" * 64,
                "primary_domain": "airline",
                "secondary_domains": [],
                "override": False,
            },
        ),
    ],
)
def test_routing_endpoints_require_real_authentication(routing_client, path, payload):
    response = routing_client.post(path, json=payload, headers={"X-User-Role": "admin"})
    assert response.status_code == 401


@pytest.mark.parametrize(
    "payload",
    [
        {"requirement": "x" * 5001},
        {"requirement": 123456},
        {"requirement": TEXT, "deploy": True},
    ],
)
def test_route_suggest_rejects_unbounded_or_extra_input(routing_client, payload):
    assert routing_client.post(SUGGEST, json=payload, headers=auth_headers()).status_code == 422


@pytest.mark.parametrize(
    "path",
    [
        "/qa/requirements/analyze",
        "/qa/requirements/R1/engineering-plan",
        "/qa/orchestrator/run",
        "/qa/requirements/route/other",
        "/bookings",
    ],
)
def test_route_confirmation_never_opens_other_production_mutations(routing_client, path):
    assert routing_client.post(path, json={}, headers=auth_headers()).status_code == 403
