"""GET /qa/tests/{test_id} lookup: exact id first, never a substring of another id.

A detail answer holds stored values only, and a missing value stays "not recorded".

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


# --- Stored values only ----------------------------------------------------------------


def _use_records(monkeypatch, *recs: dict) -> None:
    monkeypatch.setattr(evidence_explorer, "get_run_records", lambda run_id=None: ("RUN-TEST", list(recs)))


@pytest.mark.parametrize(
    "layer, name",
    [
        ("SECURITY", "auth"),
        ("DATABASE", "db"),
        ("AI_RAG", "rag"),
        ("UI_E2E", "ui"),
        ("API", "payment"),
        ("UNIT", "booking"),
    ],
)
def test_failed_record_never_holds_a_pass_line(monkeypatch, layer, name):
    rec = {
        **_record(f"pytest::tests.x.test_{name}::test_it"),
        "layer": layer,
        "status": "FAIL",
        "actual": "Test failed",
        "failure_reason": "assert 500 == 200",
    }
    _use_records(monkeypatch, rec)
    detail = evidence_explorer.get_detailed_test_evidence(rec["test_id"])
    assert (detail["status"], detail["actual_result"], detail["failure_reason"]) == (
        "FAIL",
        "Test failed",
        "assert 500 == 200",
    )
    assert "PASS" not in str(detail).upper()
    assert detail["assertions"] == []
    assert detail["http_method"] is detail["endpoint"] is detail["response_status"] is None


def test_missing_values_are_not_recorded_and_never_a_default(monkeypatch):
    _use_records(monkeypatch, {"test_id": PLAIN_ID + "_unlisted"})
    detail = evidence_explorer.get_detailed_test_evidence(PLAIN_ID + "_unlisted")
    assert detail == {
        "capability_id": "CAP-GEN-TEST",
        "test_id": PLAIN_ID + "_unlisted",
        "test_name": None,
        "domain": "",
        "layer": "",
        "feature": None,
        "priority": None,
        "status": "UNKNOWN",
        "source_file": "tests.api.test_flights",
        "source_function": "test_list_flights_unlisted",
        "run_id": "RUN-TEST",
        "execution_id": "",
        "duration_sec": 0,
        "duration_ms": 0.0,
        "duration_recorded": False,
        "timestamp": None,
        "environment": None,
        "commit_sha": None,
        "http_method": None,
        "endpoint": None,
        "response_status": None,
        "response_validation": None,
        "assertions": [],
        "preconditions": None,
        "expected_result": None,
        "actual_result": None,
        "defect_association": None,
        "failure_reason": None,
        "evidence_artifact": "",
        "sensitive_data_masked": False,
        "verification": "NOT_RECORDED",
    }


# --- The right test, not a similar one --------------------------------------------------

CATALOG = {
    "capabilities": [
        {"id": "CAP-SHORT", "source_test": "tests/api/test_x.py::test_get", "priority": "LOW"},
        {"id": "CAP-LONG", "source_test": "tests/api/test_x.py::test_get_all", "priority": "HIGH"},
        {"id": "CAP-CLASS", "source_test": "tests/api/test_x.py::TestA::test_b[a/b.py::c]", "priority": "LOW"},
        {"id": "CAP-UPPER", "source_test": "tests/api/test_x.py::test_case[YES]", "priority": "LOW"},
        {"id": "CAP-LOWER", "source_test": "tests/api/test_x.py::test_case[yes]", "priority": "LOW"},
        {"id": "CAP-UI", "source_test": "tests/ui/a11y/a.spec.ts:12:3 - Title - part", "priority": "LOW"},
        {"id": "CAP-EMPTY", "source_test": "", "priority": "LOW"},
    ]
}


@pytest.fixture
def small_catalog(monkeypatch):
    monkeypatch.setattr(evidence_explorer, "get_master_catalog", lambda: CATALOG)


@pytest.mark.parametrize(
    "test_id, cap_id",
    [
        ("pytest::tests.api.test_x::test_get", "CAP-SHORT"),
        ("pytest::tests.api.test_x::test_get_all", "CAP-LONG"),
        ("pytest::tests.api.test_x.TestA::test_b[a/b.py::c]", "CAP-CLASS"),
        ("pytest::tests.api.test_x::test_case[YES]", "CAP-UPPER"),
        ("pytest::tests.api.test_x::test_case[yes]", "CAP-LOWER"),
        ("playwright::a.spec.ts:12::Title - part", "CAP-UI"),
    ],
)
def test_record_and_catalog_entry_are_matched_exactly(small_catalog, monkeypatch, test_id, cap_id):
    assert evidence_explorer.get_capability_for_test(test_id)["id"] == cap_id
    others = [_record(t) for t in ("pytest::tests.api.test_x::test_get_all_pages", "pytest::x::test_case[Yes]")]
    _use_records(monkeypatch, *others, _record(test_id))
    assert evidence_explorer.get_detailed_test_evidence(cap_id)["test_id"] == test_id
    assert evidence_explorer.get_detailed_test_evidence(test_id)["capability_id"] == cap_id


def test_capability_is_not_shown_with_a_similar_tests_record(small_catalog, monkeypatch):
    _use_records(monkeypatch, _record("pytest::tests.api.test_x::test_get_all"), _record(""))
    assert evidence_explorer.get_detailed_test_evidence("CAP-SHORT") is None
    assert evidence_explorer.get_detailed_test_evidence("CAP-EMPTY") is None


def test_ids_that_differ_only_in_case_each_get_their_own_record(monkeypatch):
    upper, lower = "pytest::tests.a::test_v[YES]", "pytest::tests.a::test_v[yes]"
    _use_records(monkeypatch, _record(upper), _record(lower))
    for test_id in (upper, lower):
        assert evidence_explorer.get_detailed_test_evidence(test_id)["test_id"] == test_id


@pytest.mark.parametrize(
    "test_id, parts",
    [
        ("backend/tests/test_a.py::TestA::test_b", ("backend/tests/test_a.py", "TestA::test_b")),
        ("pytest::tests.api.test_a::test_b", ("tests.api.test_a", "test_b")),
        ("tests/ui/a.spec.ts:12:3 - Some title", ("tests/ui/a.spec.ts", "Some title")),
        ("tests/api/test_a.py", ("tests/api/test_a.py", "")),
    ],
)
def test_source_file_and_function_are_the_parts_of_the_id(test_id, parts):
    assert evidence_explorer._source_parts(test_id) == parts


def test_detail_reports_verification_for_records_without_a_report_digest(records):
    """A legacy stored pass (no evidence digest) is PASS_UNVERIFIED, not null."""
    assert evidence_explorer.get_detailed_test_evidence(PLAIN_ID)["verification"] == "PASS_UNVERIFIED"
    records[1]["status"] = "FAIL"
    assert evidence_explorer.get_detailed_test_evidence(PLAIN_ID)["verification"] == "FAIL"
