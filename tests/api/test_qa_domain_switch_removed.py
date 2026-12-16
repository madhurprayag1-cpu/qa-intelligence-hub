"""Roadmap P3-7: the process-wide domain switch is gone.

POST /qa/domain/switch set a runtime override on the shared DomainRegistry, so
one caller changed every other caller's default domain on the same instance.
The owner (Madhur) approved removing it and POST /qa/domain/reset on
2026-12-15. Callers pass ``domain`` per request instead; GET /qa/domain stays
and reports the instance default (QA_DOMAIN or airline).
"""

import pytest

from app.main import app
from domain_registry import domain_registry
from tests.conftest import authenticated

REMOVED = ("/qa/domain/switch", "/qa/domain/reset")


@pytest.mark.parametrize("path", REMOVED)
@pytest.mark.parametrize("email", [None, "passenger@qahub.io", "qa@qahub.io", "admin@qahub.io"])
def test_removed_domain_routes_answer_404_or_405(client, path, email):
    if email is None:
        response = client.post(path, json={"domain": "telecom"})
    else:
        with authenticated(client, email):
            response = client.post(path, json={"domain": "telecom"})

    assert response.status_code in (404, 405), response.text


def test_removed_domain_routes_are_not_in_openapi():
    paths = app.openapi()["paths"]

    for path in REMOVED:
        assert path not in paths
    assert set(paths["/qa/domain"]) == {"get"}


def test_registry_has_no_runtime_override():
    for name in ("set_active_domain", "reset_active_domain", "_runtime_override"):
        assert not hasattr(domain_registry, name)


def test_domain_status_reports_the_instance_default(client):
    status = client.get("/qa/domain")

    assert status.status_code == 200
    body = status.json()
    assert body["runtime_override_active"] is False
    assert body["active_domain"] == domain_registry.get_active_domain_id()


def test_per_request_domain_still_works_and_changes_no_other_caller(client):
    default = client.get("/qa/domain").json()["active_domain"]
    target = "telecom" if default != "telecom" else "fintech"

    with authenticated(client, "qa@qahub.io"):
        knowledge = client.get("/ai/rag/knowledge", params={"domain": target})
        query = client.post("/ai/rag/query", json={"question": "what is covered here", "domain": target})
    assert knowledge.status_code == 200 and knowledge.json()["active_domain"] == target
    assert query.status_code == 200 and query.json()["domain"] == target

    # Another caller on the same instance still gets the default.
    with authenticated(client, "passenger@qahub.io"):
        assert client.get("/ai/rag/knowledge").json()["active_domain"] == default
        assert client.post("/ai/rag/query", json={"question": "what is covered here"}).json()["domain"] == default
    assert client.get("/qa/domain").json()["active_domain"] == default
