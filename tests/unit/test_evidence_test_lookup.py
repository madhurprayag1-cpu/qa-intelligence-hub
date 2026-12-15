"""GET /qa/tests/{test_id} lookup: exact id first, never a substring of another id.

Regression: a CI snapshot recorded the contract test
``test_not_found_bodies_match_error_detail[/qa/tests/no_such_test_anywhere_xyz]``.
The old substring lookup then "found" ``no_such_test_anywhere_xyz`` inside that
parametrized id and answered 200 instead of 404.
"""

import pytest

from app.core import evidence_explorer

PARAM_ID = (
    "pytest::tests.contract.test_typed_responses_qa_ai_gate::"
    "test_not_found_bodies_match_error_detail[/qa/tests/no_such_test_anywhere_xyz]"
)
PLAIN_ID = "pytest::tests.api.test_flights::test_list_flights"
SHARED_NAME_A = "pytest::tests.api.test_a::test_shared_name"
SHARED_NAME_B = "pytest::tests.api.test_b::test_shared_name"


def _record(test_id: str) -> dict:
    return {"test_id": test_id, "domain": "platform", "layer": "API", "feature": "Lookup", "status": "PASS"}


@pytest.fixture
def records(monkeypatch):
    recs = [_record(i) for i in (PARAM_ID, PLAIN_ID, SHARED_NAME_A, SHARED_NAME_B)]
    monkeypatch.setattr(evidence_explorer, "get_run_records", lambda run_id=None: ("RUN-TEST", recs))
    return recs


def test_query_inside_a_parametrized_id_is_not_a_match(records):
    assert evidence_explorer.get_detailed_test_evidence("no_such_test_anywhere_xyz") is None


@pytest.mark.parametrize("query", ["test_list", "flights::test_list", "list_flights", "pytest::tests.api"])
def test_partial_substrings_are_not_a_match(records, query):
    assert evidence_explorer.get_detailed_test_evidence(query) is None


@pytest.mark.parametrize("query", [PARAM_ID, PLAIN_ID])
def test_exact_id_matches(records, query):
    assert evidence_explorer.get_detailed_test_evidence(query)["test_id"] == query


@pytest.mark.parametrize(
    "query",
    [
        "tests/api/test_flights.py::test_list_flights",
        "backend/tests/api/test_flights.py::test_list_flights",
        "test_flights::test_list_flights",
        "test_list_flights",
    ],
)
def test_unique_node_id_tail_still_matches(records, query):
    assert evidence_explorer.get_detailed_test_evidence(query)["test_id"] == PLAIN_ID


def test_ambiguous_function_name_is_not_guessed(records):
    assert evidence_explorer.get_detailed_test_evidence("test_shared_name") is None
    detail = evidence_explorer.get_detailed_test_evidence("tests/api/test_b.py::test_shared_name")
    assert detail["test_id"] == SHARED_NAME_B
