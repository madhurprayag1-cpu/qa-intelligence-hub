"""Roadmap P3-7 (non-breaking part): the RAG routes take the domain per request.

POST /ai/rag/query (body ``domain``) and GET /ai/rag/knowledge (query
``domain``) use the requested domain for that request only; omitting it keeps
today's behaviour (the instance's active domain). The process-global
POST /qa/domain/switch and /qa/domain/reset routes are marked deprecated in
the OpenAPI document until the owner approves removing them.
"""
from app.main import app
from tests.conftest import authenticated


def _default_domain(client) -> str:
    return client.get("/qa/domain").json()["active_domain"]


def _other_domain(client) -> str:
    return "healthcare" if _default_domain(client) != "healthcare" else "fintech"


def test_knowledge_without_domain_reports_the_active_domain(client):
    response = client.get("/ai/rag/knowledge")

    assert response.status_code == 200
    assert response.json()["active_domain"] == _default_domain(client)


def test_knowledge_with_domain_uses_it_for_that_request_only(client):
    target = _other_domain(client)
    default = _default_domain(client)

    response = client.get("/ai/rag/knowledge", params={"domain": target.upper()})

    assert response.status_code == 200
    assert response.json()["active_domain"] == target
    # Nothing global changed: the next caller still gets the default.
    assert client.get("/ai/rag/knowledge").json()["active_domain"] == default
    assert client.get("/qa/domain").json()["runtime_override_active"] is False


def test_knowledge_with_unknown_domain_answers_400(client):
    response = client.get("/ai/rag/knowledge", params={"domain": "nope"})

    assert response.status_code == 400
    assert "Unsupported domain" in response.json()["detail"]


def test_knowledge_domain_param_is_length_limited(client):
    response = client.get("/ai/rag/knowledge", params={"domain": "x" * 201})

    assert response.status_code == 422


def test_query_with_domain_uses_it_without_changing_the_default(client):
    target = _other_domain(client)
    default = _default_domain(client)

    response = client.post("/ai/rag/query", json={"question": "what is covered here", "domain": target})

    assert response.status_code == 200
    assert response.json()["domain"] == target
    assert _default_domain(client) == default


def test_query_without_domain_uses_the_active_domain(client):
    response = client.post("/ai/rag/query", json={"question": "what is covered here"})

    assert response.status_code == 200
    assert response.json()["domain"] == _default_domain(client)


def test_per_request_domain_wins_over_a_switched_instance_domain(client):
    default = _default_domain(client)
    switched = "telecom" if default != "telecom" else "fintech"
    requested = "healthcare" if default != "healthcare" else "ecommerce"
    try:
        with authenticated(client, "qa@qahub.io"):
            assert client.post("/qa/domain/switch", json={"domain": switched}).status_code == 200
        assert client.get("/ai/rag/knowledge", params={"domain": requested}).json()["active_domain"] == requested
        query = client.post("/ai/rag/query", json={"question": "what is covered here", "domain": requested})
        assert query.json()["domain"] == requested
    finally:
        with authenticated(client, "qa@qahub.io"):
            assert client.post("/qa/domain/reset").status_code == 200


def test_domain_switch_and_reset_are_marked_deprecated_in_openapi():
    paths = app.openapi()["paths"]

    assert paths["/qa/domain/switch"]["post"].get("deprecated") is True
    assert paths["/qa/domain/reset"]["post"].get("deprecated") is True
    for path in ("/qa/domain/switch", "/qa/domain/reset"):
        assert "removed after owner approval" in " ".join(paths[path]["post"]["description"].split())
    # The replacements are documented as optional per-request inputs.
    knowledge_params = {p["name"]: p for p in paths["/ai/rag/knowledge"]["get"]["parameters"]}
    assert knowledge_params["domain"]["required"] is False
    assert paths["/ai/rag/knowledge"]["get"].get("deprecated") is not True
    assert paths["/ai/rag/query"]["post"].get("deprecated") is not True
