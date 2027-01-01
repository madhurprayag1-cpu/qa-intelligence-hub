"""Compact history exports only exact, trusted source metadata; never expose raw evidence."""

import base64
import gzip
import hashlib
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "qa-engine"))
from export_test_history import export, read_sidecar  # noqa: E402

SHA = "a" * 40
RUN = "123"
REPO = "owner/project"
ATTEMPT = "2"
STAMP = "2027-01-01T00:00:00Z"
RUN_ID = "RUN-CI-123-AAAAAAAA-A2"
NAME = RUN_ID + ".json.gz.b64"


def case(ident, status="FAIL"):
    return {
        "test_id": ident,
        "stable_test_id": ident,
        "status": status,
        "timestamp": STAMP,
        "commit_sha": SHA,
        "duration": 1.0,
        "failure_reason": "sensitive text",
        "evidence": "raw logs secret-value",
        "actual": "Playwright result (flaky)" if status == "FAIL" else "Runner reported pass",
        "evidence_events_sha256": "b" * 64,
        "evidence_level": {
            "pytest": "pytest_execution_events",
            "playwright": "playwright_step_events",
            "vitest": "vitest_runner_events",
        }[ident.split("::")[0]],
        "attempts": [
            {"retry": 0, "status": "failed", "duration_ms": 200, "message": "sensitive text"},
            {"retry": 1, "status": "passed", "duration_ms": 300, "logs": "secret"},
        ]
        if status == "FAIL"
        else [{"retry": 0, "status": "passed", "duration_ms": 200}],
    }


def fixture(path, cases=None, mutate=None):
    cases = cases if cases is not None else [case("playwright::suite.spec.ts::example > test")]
    source = {
        "provider": "GitHub Actions",
        "workflow_run_id": 123,
        "run_attempt": 2,
        "tested_revision": SHA,
        "workflow_run_url": f"https://github.com/{REPO}/actions/runs/123",
        "evidence_method": "Generated in CI from this run's Pytest and optional Vitest JUnit XML and Playwright JSON reports",
    }
    snapshot = {
        "run_id": RUN_ID,
        "commit_sha": SHA,
        "timestamp": STAMP,
        "source": source,
        "records": cases,
        "total_tests": len(cases),
        "failed_tests": sum(r["status"] == "FAIL" for r in cases),
        "passed_tests": sum(r["status"] == "PASS" for r in cases),
        "skipped_tests": sum(r["status"] == "SKIPPED" for r in cases),
    }
    if mutate:
        mutate(snapshot)
    manifest = {k: v for k, v in snapshot.items() if k != "records"}
    manifest["records_file"] = f".qa/evidence/{NAME}"
    raw = json.dumps(snapshot).encode()
    encoded = base64.b64encode(gzip.compress(raw))
    manifest["records_sha256"] = hashlib.sha256(encoded).hexdigest()
    manifest["records_decoded_sha256"] = hashlib.sha256(raw).hexdigest()
    (path / NAME).write_bytes(encoded)
    (path / "latest_evidence.json").write_text(json.dumps(manifest))
    return path


def perform(tmp_path):
    return export(tmp_path, tmp_path / "out", revision=SHA, run_id=RUN, attempt=ATTEMPT, repository=REPO)


def test_red_history_keeps_only_verifiable_outcome_and_attempts(tmp_path):
    fixture(tmp_path, [case("playwright::suite.spec.ts::example > test"), case("vitest::test.ts::pass", "PASS")])
    path, omitted = perform(tmp_path)
    observed = read_sidecar(path)
    assert omitted == 0
    assert path.name == NAME
    assert observed["source"]["workflow_run_url"].endswith("/123/attempts/2")
    assert observed["records"][0]["status"] == "FAIL"
    assert observed["records"][0]["flaky"] is True
    assert observed["records"][0]["attempts"][1] == {"retry": 1, "status": "passed", "duration_ms": 300}
    assert "sensitive text" not in json.dumps(observed) and "secret" not in json.dumps(observed)
    assert observed["records"][1]["status"] == "PASS"


def test_unsafe_identity_omitted_not_transformed(tmp_path):
    fixture(tmp_path, [case("pytest::a::b[private@example.com]"), case("pytest::a::safe")])
    path, omitted = perform(tmp_path)
    assert omitted == 1
    assert [r["test_id"] for r in read_sidecar(path)["records"]] == ["pytest::a::safe"]


@pytest.mark.parametrize(
    "field,value",
    [
        ("tested_revision", "b" * 40),
        ("workflow_run_id", 999),
        ("run_attempt", 1),
        ("workflow_run_url", "https://example.org"),
        ("evidence_method", "Legacy snapshot"),
    ],
)
def test_reject_wrong_native_identity_or_legacy_snapshot(tmp_path, field, value):
    fixture(tmp_path, mutate=lambda snapshot: snapshot["source"].__setitem__(field, value))
    with pytest.raises(ValueError):
        perform(tmp_path)


def test_reject_count_mismatch(tmp_path):
    fixture(tmp_path, mutate=lambda snapshot: snapshot.__setitem__("failed_tests", 0))
    with pytest.raises(ValueError):
        perform(tmp_path)


def test_duplicate_ids_rejected(tmp_path):
    fixture(tmp_path, [case("pytest::a::b"), case("pytest::a::b")])
    with pytest.raises(ValueError, match="Duplicate"):
        perform(tmp_path)


@pytest.mark.parametrize("field", ["records_sha256", "records_decoded_sha256"])
def test_reject_missing_or_mismatched_digest(tmp_path, field):
    fixture(tmp_path)
    manifest_path = tmp_path / "latest_evidence.json"
    manifest = json.loads(manifest_path.read_text())
    manifest.pop(field)
    manifest_path.write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match="digest mismatch"):
        perform(tmp_path)


def test_history_publication_is_bounded_read_only_and_accepts_only_native_main():
    workflow = (ROOT / ".github/workflows/publish-test-evidence.yml").read_text()
    build, publish = workflow.split("\n  publish:\n", 1)
    assert "branch=main&event=push&status=completed&per_page=50" in build
    assert '.head_branch=="main"' in build and '.event=="push"' in build
    assert '.conclusion=="success" or .conclusion=="failure"' in build
    assert ".head_repository.full_name" in build
    assert "--name test-explorer-snapshot" in build
    assert "export_test_history.py" in build and "export_test_history.py" not in publish
    assert "HISTORY_DIR: .qa/test-history" in build and "COMPACT[@]:50" in publish
    assert "setup-python" not in publish and "setup-node" not in publish
    assert "latest_changed=false" in build


@pytest.mark.parametrize(
    "field,value",
    [
        ("evidence_events_sha256", None),
        ("evidence_events_sha256", "wrong-digest"),
        ("evidence_level", "runner_report"),
        ("evidence_level", "playwright_step_events"),
        ("evidence_gap", True),
    ],
)
def test_unsupported_pass_history_is_blocked_not_product_failure(tmp_path, field, value):
    row = case("pytest::a::b", "PASS")
    row[field] = value
    fixture(tmp_path, [row])
    path, omitted = perform(tmp_path)
    payload = read_sidecar(path)
    assert omitted == 0
    assert payload["passed_tests"] == 0 and payload["failed_tests"] == 1
    assert payload["evidence_gap_cases"] == 1
    assert payload["records"][0]["evidence_gap"] is True
    assert payload["records"][0]["status"] == "FAIL"
    assert "product failure not established" in payload["records"][0]["failure_reason"]
    assert payload["records"][0]["flaky"] is False


def test_snapshot_evidence_gap_fail_is_not_reclassified_as_product_failure(tmp_path):
    row = case("pytest::a::b")
    row["evidence_gap"] = True
    fixture(tmp_path, [row])
    path, _ = perform(tmp_path)
    observed = read_sidecar(path)["records"][0]
    assert observed["evidence_gap"] is True and observed["flaky"] is False
    assert "product failure not established" in observed["failure_reason"]
