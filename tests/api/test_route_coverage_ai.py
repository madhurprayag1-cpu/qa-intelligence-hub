"""HTTP tests for AI router error paths (gap review S7: 400/422 untested).

Business rules pinned here:
- an unsupported domain answers 400 and names the supported domains;
- a rejected knowledge ingest leaves the shared RAG index unchanged;
- input caps (question length, k, min_score, log size, ID size) answer 422
  before any agent or retrieval work runs;
- the API text of the payload checker routes says that they send no HTTP request.
"""

import pytest

from domain_registry import domain_registry
from tests.helpers.sessions import _qa_staff_session  # noqa: F401  (autouse fixture: QA staff session)


def _locs(response) -> list:
    return [error["loc"] for error in response.json()["detail"]]


def test_rag_query_with_unsupported_domain_is_400_listing_supported_domains(client):
    response = client.post("/ai/rag/query", json={"question": "baggage policy", "domain": "nope"})

    assert response.status_code == 400
    detail = response.json()["detail"]
    assert "Unsupported domain 'nope'" in detail
    for domain_id in domain_registry.list_domain_ids():
        assert domain_id in detail


def test_knowledge_ingest_with_unsupported_domain_is_400_and_indexes_nothing(client):
    before = client.get("/ai/rag/knowledge").json()["total_chunks"]

    response = client.post(
        "/ai/rag/knowledge",
        json={"document_id": "DOC-S7-REJECTED", "text": "Synthetic text that must not be indexed.", "domain": "nope"},
    )

    assert response.status_code == 400
    assert "Unsupported domain 'nope'" in response.json()["detail"]
    after = client.get("/ai/rag/knowledge").json()
    assert after["total_chunks"] == before
    assert set(after) == {"total_chunks", "active_domain", "registered_domains"}


@pytest.mark.parametrize(
    "payload, loc",
    [
        ({"document_id": "D", "text": "long enough text"}, ["body", "document_id"]),
        ({"document_id": "DOC-1", "text": "abc"}, ["body", "text"]),
        ({"text": "long enough text"}, ["body", "document_id"]),
    ],
)
def test_knowledge_ingest_validation_is_422(client, payload, loc):
    response = client.post("/ai/rag/knowledge", json=payload)

    assert response.status_code == 422
    assert loc in _locs(response)


@pytest.mark.parametrize(
    "payload, loc",
    [
        ({"question": "ab"}, ["body", "question"]),
        ({}, ["body", "question"]),
        ({"question": "x" * 2001}, ["body", "question"]),
        ({"question": "baggage", "k": 0}, ["body", "k"]),
        ({"question": "baggage", "min_score": 1.5}, ["body", "min_score"]),
        ({"question": "baggage", "min_score": -0.1}, ["body", "min_score"]),
    ],
)
def test_rag_query_validation_is_422(client, payload, loc):
    response = client.post("/ai/rag/query", json=payload)

    assert response.status_code == 422
    assert loc in _locs(response)


@pytest.mark.parametrize(
    "payload, loc",
    [
        ({"answer": "", "context": "context"}, ["body", "answer"]),
        ({"answer": "answer", "context": ""}, ["body", "context"]),
        ({"answer": "answer"}, ["body", "context"]),
    ],
)
def test_groundedness_validation_is_422(client, payload, loc):
    response = client.post("/ai/evaluate/groundedness", json=payload)

    assert response.status_code == 422
    assert loc in _locs(response)


def test_rca_rejects_oversized_logs_with_422(client):
    response = client.post("/ai/rca", json={"logs": "x" * 20_001})

    assert response.status_code == 422
    assert ["body", "logs"] in _locs(response)


def test_remediate_rejects_oversized_defect_id_before_running_regression(client):
    response = client.post("/ai/rca/remediate", json={"defect_id": "D" * 201, "run_regression": True})

    assert response.status_code == 422
    assert ["body", "defect_id"] in _locs(response)


def test_security_scan_suite_rejects_non_list_suite_with_422(client):
    response = client.post("/ai/security/scan-suite", json={"suite": "not-a-list"})

    assert response.status_code == 422
    assert ["body", "suite"] in _locs(response)


@pytest.mark.parametrize("path", ["/ai/security/audit", "/ai/security/scan-suite"])
def test_payload_checker_routes_are_not_described_as_dast_scans(client, path):
    description = client.get("/openapi.json").json()["paths"][path]["post"]["description"]

    assert "No HTTP request is sent, so this is not DAST" in " ".join(description.split())
    assert "DAST batch scan" not in description
    assert "automated DAST" not in description
