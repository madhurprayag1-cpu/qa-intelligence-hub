"""Stored outcome counts must never masquerade as independently verified proof."""

from app.core import evidence_explorer

SHA = "a" * 40


def record(test_id, status, **extra):
    return {"test_id": test_id, "feature": test_id, "status": status, "domain": "platform", "layer": "UNIT", **extra}


def event_record(test_id, status, **extra):
    return record(
        test_id,
        status,
        commit_sha=SHA,
        evidence_report_sha256="1" * 64,
        evidence_events_sha256="2" * 64,
        evidence_level="pytest_execution_events",
        recorded_source={"path": "tests/unit/test_it.py", "line": 4},
        proof_items=[
            {"kind": "assertion", "path": "tests/unit/test_it.py", "line": 4, "expected": "12", "actual": "12"}
        ],
        **extra,
    )


def test_coverage_counts_entire_exact_run_not_filtered_page(monkeypatch):
    rows = [
        record("legacy", "PASS"),
        event_record("partial", "PASS", semantic_proof_status="verified"),
        record("gap", "FAIL", evidence_gap=True),
        record("skip", "SKIPPED"),
    ]
    monkeypatch.setattr(
        evidence_explorer, "_load_run", lambda run_id: ("RUN-TEST", {"commit_sha": SHA, "records": rows})
    )
    monkeypatch.setattr(evidence_explorer, "get_capability_for_test", lambda _: None)
    answer = evidence_explorer.get_paginated_tests("RUN-TEST", status="PASS", page=1, limit=1)
    assert answer["total"] == 2
    assert answer["proof_coverage"] == {
        "total_records": 4,
        "stored_pass": 2,
        "stored_fail": 1,
        "stored_other": 1,
        "runner_event_backed": 1,
        "runner_evidence_unavailable": 3,
        "explicit_evidence_gaps": 1,
        "semantic_verified": 0,
        "semantic_partial": 1,
        "semantic_unavailable": 3,
        "verified_pass": 0,
        "pass_unverified": 2,
    }
    assert answer["items"][0]["proof"]["semantic_status"] == "unavailable"
    second = evidence_explorer.get_paginated_tests("RUN-TEST", status="PASS", page=2, limit=1)
    assert second["items"][0]["proof"] == {
        "runner_event_backed": True,
        "evidence_gap": False,
        "semantic_status": "partial",
        "verification": "PASS_UNVERIFIED",
    }


def test_wrong_revision_and_bare_digest_do_not_establish_proof():
    row = event_record("different-revision", "PASS")
    assert evidence_explorer._case_proof(row, "b" * 40) == {
        "runner_event_backed": False,
        "evidence_gap": False,
        "semantic_status": "unavailable",
        "verification": "PASS_UNVERIFIED",
    }
    row.pop("proof_items")
    assert evidence_explorer._case_proof(row, SHA)["runner_event_backed"] is False


def test_empty_missing_run_has_no_proof_coverage(monkeypatch):
    monkeypatch.setattr(evidence_explorer, "_load_run", lambda _run_id: None)
    assert evidence_explorer.get_paginated_tests()["proof_coverage"] is None
    assert evidence_explorer.get_paginated_tests("nonexistent") is None


def test_run_summary_uses_actual_records_not_stale_manifest_count(monkeypatch):
    monkeypatch.setattr(evidence_explorer, "get_master_catalog", lambda: {"capabilities": []})
    summary = evidence_explorer._summarize_run_data(
        "historical",
        {
            "total_tests": 999,
            "commit_sha": SHA,
            "records": [record("legacy", "PASS")],
        },
    )
    assert summary["total_tests"] == 999  # preserve the legacy summary contract
    assert summary["proof_coverage"]["total_records"] == 1
    assert summary["proof_coverage"]["semantic_unavailable"] == 1


def _patch(monkeypatch, rows):
    monkeypatch.setattr(
        evidence_explorer, "_load_run", lambda run_id: ("RUN-TEST", {"commit_sha": SHA, "records": rows})
    )
    monkeypatch.setattr(evidence_explorer, "get_capability_for_test", lambda _: None)


def test_pass_without_paired_operands_is_pass_unverified(monkeypatch):
    rows = [record("legacy", "PASS"), event_record("paired", "PASS", semantic_proof_status="verified")]
    _patch(monkeypatch, rows)
    answer = evidence_explorer.get_paginated_tests("RUN-TEST", page=1, limit=10)
    by_id = {t["test_id"]: t["proof"]["verification"] for t in answer["items"]}
    assert by_id["legacy"] == "PASS_UNVERIFIED"


def test_pass_with_partial_semantic_is_never_verified(monkeypatch):
    _patch(monkeypatch, [event_record("paired", "PASS", semantic_proof_status="verified")])
    answer = evidence_explorer.get_paginated_tests("RUN-TEST", page=1, limit=10)
    assert answer["items"][0]["proof"]["semantic_status"] == "partial"
    assert answer["items"][0]["proof"]["verification"] == "PASS_UNVERIFIED"


def test_fail_flaky_and_other_keep_their_own_verdict(monkeypatch):
    rows = [record("f", "FAIL"), record("k", "FLAKY"), record("s", "SKIPPED")]
    _patch(monkeypatch, rows)
    answer = evidence_explorer.get_paginated_tests("RUN-TEST", page=1, limit=10)
    by_id = {t["test_id"]: t["proof"]["verification"] for t in answer["items"]}
    assert by_id == {"f": "FAIL", "k": "FLAKY", "s": "NOT_RECORDED"}


def test_proof_coverage_counts_unverified_passes_separately(monkeypatch):
    rows = [record("a", "PASS"), event_record("b", "PASS"), record("c", "FAIL")]
    _patch(monkeypatch, rows)
    coverage = evidence_explorer.get_paginated_tests("RUN-TEST", page=1, limit=10)["proof_coverage"]
    assert coverage["pass_unverified"] == 2
    assert coverage["verified_pass"] == 0
