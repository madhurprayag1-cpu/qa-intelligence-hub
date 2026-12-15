"""Known gap (roadmap P3-7): POST /qa/domain/switch changes process-global state.

The switch sets a runtime override on the shared DomainRegistry, so it changes
the default domain for every other caller served by the same instance until
someone resets it. Removing or reshaping the endpoint is a breaking API change
that needs the owner's approval; until then this test pins today's behaviour.
The non-breaking part has landed: /ai/rag/query and /ai/rag/knowledge take a
per-request ``domain`` and switch/reset are marked deprecated
(tests/api/test_rag_per_request_domain.py). When the owner approves removing
switch/reset, delete this test.
"""
from tests.conftest import authenticated


def test_known_gap_domain_switch_changes_other_callers_defaults(client):
    default = client.get("/qa/domain").json()["default_domain"]
    target = "telecom" if default != "telecom" else "fintech"
    try:
        with authenticated(client, "qa@qahub.io"):
            assert client.post("/qa/domain/switch", json={"domain": target}).status_code == 200
        # Other callers on the same instance now get the switched domain as their default.
        with authenticated(client, "passenger@qahub.io"):
            assert client.get("/ai/rag/knowledge").json()["active_domain"] == target
        status = client.get("/qa/domain").json()
        assert status["active_domain"] == target and status["runtime_override_active"] is True
    finally:
        with authenticated(client, "qa@qahub.io"):
            assert client.post("/qa/domain/reset").status_code == 200
    assert client.get("/qa/domain").json()["active_domain"] == default
