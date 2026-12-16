"""The production smoke profile's API checks pass against the real app in production mode.

Runs each JSON API check of ``.qa/deploy-smoke.json`` (profile ``production``)
through the FastAPI app with the public-demo production guard switched on, and
evaluates the response with the smoke tool's own assertions. A check that the
production guard would hide (404/403), or whose expected fields the route does
not return, fails here instead of on the first post-deploy run.
"""

import pytest

import deploy_smoke
from app.core.config import settings
from app.core.production_safety import ProductionSafetyMiddleware

# SPA checks are served by Vercel's CDN, not by the API, so they are not run here.
_API_CHECKS = [
    c
    for c in deploy_smoke.load_profile(deploy_smoke.DEFAULT_CONFIG, "production")["checks"]
    if c.get("content_type") == "application/json"
]


@pytest.fixture
def production_client(client, monkeypatch):
    monkeypatch.setattr(settings, "environment", "production")
    ProductionSafetyMiddleware.reset_rate_limits()
    yield client
    ProductionSafetyMiddleware.reset_rate_limits()


def test_profile_has_api_checks_for_every_domain_and_evidence():
    paths = {c["path"].split("?", 1)[0] for c in _API_CHECKS}
    assert {
        "/airports",
        "/fintech/defects",
        "/healthcare/practitioners",
        "/telecom/plans",
        "/ecommerce/products",
        "/qa/evidence/latest",
    } <= paths


@pytest.mark.parametrize("check", _API_CHECKS, ids=[c["name"] for c in _API_CHECKS])
def test_api_check_passes_against_production_guarded_app(production_client, check):
    response = production_client.get(check["path"])
    result = deploy_smoke.HttpResult(
        response.status_code, {k.lower(): v for k, v in response.headers.items()}, response.content, 0.0
    )
    # Latency budgets are for the deployed app (cold starts), not for this in-process call.
    assertions = {k: v for k, v in check.items() if k != "max_latency_ms"}
    if check["name"] == "api-health":
        # /health reports the runtime environment; the guard is on, but the
        # test app's settings are not a Vercel deployment's.
        assertions["json_equals"] = {k: v for k, v in check["json_equals"].items() if k != "environment"}
    assert deploy_smoke._check_response(assertions, result) == []


def test_fixture_really_applies_the_production_guard(production_client):
    # A sensitive read the guard hides: proves the checks above ran with it on.
    assert production_client.get("/fintech/accounts").status_code == 404
