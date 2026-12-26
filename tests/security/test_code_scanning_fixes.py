"""Regression tests for the CodeQL high-severity fixes.

- py/path-injection: evidence run IDs from API callers must never reach the filesystem
  as a path (backend/app/core/evidence_explorer.py).
- py/polynomial-redos: the self-healing agent must handle adversarial or oversized DOM
  snippets in bounded time (ai-engine/agents.py, POST /qa/self-heal/selector).
"""

import json
import time

import pytest
from fastapi.testclient import TestClient

from agents import MAX_DOM_SNIPPET_CHARS, UIHealingAgent
from app.core import evidence_explorer
from app.core.evidence_explorer import _find_run_file


@pytest.fixture
def evidence_tree(tmp_path):
    evidence_dir = tmp_path / ".qa" / "evidence"
    evidence_dir.mkdir(parents=True)
    (evidence_dir / "RUN-CI-1-ABCDEF12.json").write_text(json.dumps({"run_id": "RUN-CI-1-ABCDEF12", "records": []}))
    # A JSON file outside the evidence directory that a traversal would try to read.
    (tmp_path / ".qa" / "secret.json").write_text(json.dumps({"run_id": "../secret", "records": [{"leak": True}]}))
    return evidence_dir


def test_find_run_file_returns_matching_evidence_file(evidence_tree):
    assert _find_run_file(evidence_tree, "RUN-CI-1-ABCDEF12") == evidence_tree / "RUN-CI-1-ABCDEF12.json"


@pytest.mark.parametrize(
    "run_id",
    ["../secret", "..\\secret", "../../package", "/etc/passwd", "RUN/../../secret", "", ".", "..", "RUN CI", "a" * 200],
)
def test_find_run_file_rejects_traversal_and_malformed_ids(evidence_tree, run_id):
    assert _find_run_file(evidence_tree, run_id) is None


def test_run_records_never_read_outside_evidence_dir(evidence_tree, monkeypatch):
    monkeypatch.setattr(evidence_explorer, "_REPO_ROOT", evidence_tree.parent.parent)
    actual_run_id, records = evidence_explorer.get_run_records("../secret")
    assert {"leak": True} not in records
    assert actual_run_id != "../secret"
    assert evidence_explorer.get_run_detail("../secret") is None


def test_tests_endpoint_rejects_traversal_run_id(client: TestClient):
    response = client.get("/qa/tests", params={"run_id": "../../package"})
    assert response.status_code == 404
    assert set(response.json()) <= {"detail", "error_code", "request_id"}


def test_self_heal_endpoint_rejects_oversized_dom_snippet(client: TestClient):
    payload = {"broken_selector": "#gone", "dom_snippet": "<div>" + "a" * MAX_DOM_SNIPPET_CHARS + "</div>"}
    response = client.post("/qa/self-heal/selector", json=payload)
    assert response.status_code == 422


def test_agent_refuses_oversized_dom_snippet():
    agent = UIHealingAgent()
    snippet = '<button data-testid="x">Go</button>' + " " * MAX_DOM_SNIPPET_CHARS
    result = agent.heal_selector(broken_selector="#gone", dom_snippet=snippet)
    assert result["status"] == "HEALING_FAILED"
    assert agent.count_matches("page.getByTestId('x')", snippet) == 0


@pytest.mark.parametrize(
    "snippet",
    [
        "<button" * 14_000,  # unclosed opening tags
        "<a " + "x" * 90_000,  # tag never closed
        '<div class="' + "'" * 90_000,  # unterminated attribute
        "<div>" * 18_000 + "text" * 2_000,  # deep nesting with text
        '<input type="button" ' * 4_000,  # repeated attribute prefixes
    ],
)
def test_adversarial_dom_snippets_are_processed_quickly(snippet):
    assert len(snippet) <= MAX_DOM_SNIPPET_CHARS
    agent = UIHealingAgent()
    started = time.perf_counter()
    agent.heal_selector(broken_selector="#gone", dom_snippet=snippet)
    for selector in (
        "page.getByRole('button', { name: 'Go' })",
        "page.getByRole('link', { name: 'Go' })",
        "page.getByText('Go')",
    ):
        agent.count_matches(selector, snippet)
    assert time.perf_counter() - started < 5.0


def test_role_button_text_and_entities_are_matched():
    agent = UIHealingAgent()
    snippet = (
        '<div role="button" class="chip">Add Bag</div>'
        '<input type="submit" value="Pay Now" />'
        '<span class="title">Fares &amp; Fees</span>'
    )
    assert agent.count_matches("page.getByRole('button', { name: 'Add Bag' })", snippet) == 1
    assert agent.count_matches("page.getByRole('button', { name: 'Pay Now' })", snippet) == 1
    # The page shows "Fares & Fees"; a locator with "&amp;" finds nothing there.
    assert agent.count_matches("page.getByText('Fares & Fees')", snippet) == 1
    assert agent.count_matches("page.getByText('Fares &amp; Fees')", snippet) == 0
    result = agent.heal_selector(broken_selector=".title-old", dom_snippet=snippet)
    assert "page.getByText('Fares & Fees', { exact: true })" in result["candidates"]
