"""POST /quality-gate/evaluate caps its free-form metadata (roadmap P2-9)."""

import pytest
from fastapi.testclient import TestClient

from app.routers import quality_gate
from tests.conftest import authenticated

BASE = {"policy_name": "DEV_PR_FAST", "total_tests": 10, "passed_tests": 10, "rag_groundedness_score": 0.95}


@pytest.fixture(autouse=True)
def _qa_staff_session(client):
    with authenticated(client, "qa@qahub.io"):
        yield


def test_small_metadata_is_accepted(client: TestClient):
    res = client.post("/quality-gate/evaluate", json={**BASE, "metadata": {"branch": "main", "sha": "abc123"}})
    assert res.status_code == 200


def test_metadata_at_the_key_cap_is_accepted(client: TestClient):
    metadata = {f"k{i}": i for i in range(quality_gate.MAX_METADATA_KEYS)}
    res = client.post("/quality-gate/evaluate", json={**BASE, "metadata": metadata})
    assert res.status_code == 200


def test_metadata_with_too_many_keys_gets_422(client: TestClient):
    metadata = {f"k{i}": i for i in range(quality_gate.MAX_METADATA_KEYS + 1)}
    res = client.post("/quality-gate/evaluate", json={**BASE, "metadata": metadata})
    assert res.status_code == 422
    assert "metadata" in res.text


def test_oversized_metadata_gets_422(client: TestClient):
    metadata = {"blob": "x" * (quality_gate.MAX_METADATA_CHARS + 1)}
    res = client.post("/quality-gate/evaluate", json={**BASE, "metadata": metadata})
    assert res.status_code == 422
    assert "metadata" in res.text


def test_deeply_nested_oversized_metadata_gets_422(client: TestClient):
    metadata = {"nested": {"list": ["y" * 1000] * (quality_gate.MAX_METADATA_CHARS // 1000 + 1)}}
    res = client.post("/quality-gate/evaluate", json={**BASE, "metadata": metadata})
    assert res.status_code == 422
