import base64
import gzip
import hashlib
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "qa-engine"))
from proof_inventory import (
    audit,
    load_native,
    load_snapshot,
    normalized_record,
    public_identity,
    safe_source,
    source_domain,
)  # noqa: E402

SHA = "a" * 40
RUN = "RUN-CI-7-AAAAAAAA"


def record(ident="pytest::suite::case"):
    return {
        "test_id": ident,
        "stable_test_id": ident,
        "commit_sha": SHA,
        "domain": "fintech",
        "status": "PASS",
        "recorded_source": {"path": "tests/domains/fintech/test_case.py", "line": 8},
        "evidence_events_sha256": "b" * 64,
        "evidence_report_sha256": "d" * 64,
        "evidence_level": "pytest_execution_events",
        "proof_items": [{"kind": "execution"}],
    }


def comparison(actual="12", expected="12", description="Synthetic typed equality: passed"):
    return {
        "kind": "assertion",
        "actual": actual,
        "expected": expected,
        "description": description,
        "path": "tests/domains/fintech/test_case.py",
        "line": 9,
    }


def test_counts_distinguish_execution_from_semantic_proof_and_missing_evidence():
    partial = record("pytest::suite::partial")
    partial["proof_items"].append(comparison())
    partial["semantic_proof_status"] = "verified"  # Unsupported completeness claim.
    partial["semantic_proof_complete"] = True
    partial["independent_oracle_sha256"] = "c" * 64
    gap = record("pytest::suite::gap")
    gap.pop("evidence_events_sha256")
    data = audit({}, [normalized_record(r, SHA) for r in [record(), partial, gap]])
    assert data["counts"] == {
        "cases": 3,
        "verified": 0,
        "partial": 1,
        "unverified": 2,
        "evidence_gaps": 1,
        "recorded_execution": 2,
        "source_line_unavailable": 0,
        "native_pass": 3,
        "native_fail": 0,
        "native_skipped": 0,
    }
    assert data["by_runner"]["pytest"]["cases"] == 3
    assert data["by_domain"]["fintech"]["partial"] == 1
    assert all("proof_items" not in row for row in data["missing_semantic_proof"])


def test_invalid_operand_proof_is_not_partial_or_published():
    row = record()
    row["proof_items"].append(comparison('"PRIVATE_SENTINEL"', '"PRIVATE_SENTINEL"'))
    result = audit({}, [normalized_record(row, SHA)])
    assert result["counts"]["unverified"] == 1
    assert "PRIVATE_SENTINEL" not in json.dumps(result)


def test_duplicate_and_stale_identity_rejected():
    row = normalized_record(record(), SHA)
    with pytest.raises(ValueError, match="Duplicate"):
        audit({}, [row, row])
    with pytest.raises(ValueError, match="Stale"):
        normalized_record(record(), "c" * 40)


def test_unsafe_source_and_unclassified_domain_are_not_inferred():
    assert safe_source({"path": "tests/../private.py", "line": 1}) is None
    assert safe_source({"path": "tests/safe.py", "line": 0}) is None
    assert source_domain({"path": "tests/domains/fintech/safe.py", "line": 1}) == "fintech"
    assert source_domain({"path": "tests/domains/fintech/healthcare/safe.py", "line": 1}) == "unclassified"
    ident, redacted = public_identity("pytest::suite::case[user@example.com]", "pytest")
    assert redacted and "@" not in ident


def test_snapshot_exact_artifact_and_digest_validation(tmp_path):
    source = {"tested_revision": SHA, "workflow_run_id": 7, "run_attempt": 1}
    payload = {
        "run_id": RUN,
        "commit_sha": SHA,
        "source": source,
        "records": [record()],
        "total_tests": 1,
        "passed_tests": 1,
        "failed_tests": 0,
        "skipped_tests": 0,
    }
    raw = json.dumps(payload).encode()
    encoded = base64.b64encode(gzip.compress(raw))
    name = RUN + ".json.gz.b64"
    path = tmp_path / name
    path.write_bytes(encoded)
    manifest = {k: v for k, v in payload.items() if k != "records"}
    manifest.update(
        records_file=".qa/evidence/" + name,
        records_sha256=hashlib.sha256(encoded).hexdigest(),
        records_decoded_sha256=hashlib.sha256(raw).hexdigest(),
    )
    manifest_path = tmp_path / "latest_evidence.json"
    manifest_path.write_text(json.dumps(manifest))
    # Exact SHA is abbreviated uppercase in native identity.
    _, rows = load_snapshot(manifest_path, SHA)
    assert len(rows) == 1
    manifest["records_sha256"] = "f" * 64
    manifest_path.write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match="digest mismatch"):
        load_snapshot(manifest_path, SHA)
    with pytest.raises(ValueError, match="Stale"):
        load_snapshot(manifest_path, "b" * 40)


def test_native_manifest_recomputed_and_tamper_rejected(tmp_path):
    from per_case_evidence import make_manifest

    raw = b'<testsuites><testsuite tests="1" failures="0" errors="0" skipped="0"><testcase classname="tests.unit.test_x" name="test_one" time="0.01"/></testsuite></testsuites>'
    records = [
        {
            "event": "stage",
            "sequence": i,
            "junit_identity": ["tests.unit.test_x", "test_one"],
            "outcome": "passed",
            "stage": stage,
            "source": {"path": "tests/unit/test_x.py", "line": 8},
            "assertion_pass_events_since_previous_stage": 1 if stage == "call" else 0,
        }
        for i, stage in enumerate(("setup", "call", "teardown"), 1)
    ]
    records.append({"event": "session_finish", "sequence": 4, "exitstatus": 0, "stage_reports": 3})
    events = "\n".join(json.dumps(r) for r in records).encode()
    manifest = make_manifest(
        raw, runner="pytest", revision=SHA, run_id="7", run_attempt="1", job="backend", events=events
    )
    report_path, event_path, manifest_path = (
        tmp_path / "report.xml",
        tmp_path / "events.jsonl",
        tmp_path / "manifest.json",
    )
    report_path.write_bytes(raw)
    event_path.write_bytes(events)
    manifest_path.write_text(json.dumps(manifest))
    _, rows = load_native(manifest_path, report_path, event_path, SHA)
    assert rows[0]["actual_assertion_events"] == 1 and rows[0]["semantic"] == "unverified"
    assert rows[0]["recorded_execution"] is True
    manifest["passed"] = 99
    manifest_path.write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match="identity mismatch"):
        load_native(manifest_path, report_path, event_path, SHA)


def test_path_only_runner_evidence_is_correlated_not_a_gap():
    row = record()
    row["recorded_source"]["line"] = None
    row["proof_items"].append(comparison())
    result = audit({}, [normalized_record(row, SHA)])
    assert result["counts"]["recorded_execution"] == 1
    assert result["counts"]["evidence_gaps"] == 0
    assert result["counts"]["source_line_unavailable"] == 1
    assert result["counts"]["partial"] == 1
    row["proof_items"][-1]["line"] = None
    assert audit({}, [normalized_record(row, SHA)])["counts"]["unverified"] == 1


def test_missing_report_digest_is_real_evidence_gap():
    row = record()
    row.pop("evidence_report_sha256")
    result = audit({}, [normalized_record(row, SHA)])
    assert result["counts"]["recorded_execution"] == 0
    assert result["counts"]["evidence_gaps"] == 1


@pytest.mark.parametrize(
    "actual,expected,description,valid",
    [
        ("200", "200", "Native HTTP status equality: passed", True),
        ("403", "200", "Native HTTP status equality: failed", True),
        ("600", "600", "Native HTTP status equality: passed", False),
        ("99", "99", "Native HTTP status equality: passed", False),
        ("true", "true", "Native HTTP status equality: passed", False),
        ("403", "200", "Native HTTP status equality: passed", False),
        ("200.0", "200", "Native HTTP status equality: passed", False),
    ],
)
def test_native_http_status_partial_proof_only(actual, expected, description, valid):
    row = record()
    row["proof_items"].append(comparison(actual, expected, description))
    normalized = normalized_record(row, SHA)
    assert normalized["semantic"] == ("partial" if valid else "unverified")
    assert normalized["native_http_comparison_events"] == int(valid)
    assert normalized["synthetic_comparison_events"] == 0
    row["proof_items"][-1]["line"] = None
    assert normalized_record(row, SHA)["semantic"] == "unverified"
