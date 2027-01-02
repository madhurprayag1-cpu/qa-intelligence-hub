"""Unit tests for qa-engine/ci_evidence_snapshot.py (CI-generated Test Explorer snapshot)."""

import base64
import gzip
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "qa-engine"))
import ci_evidence_snapshot as snap  # noqa: E402

SHA = "a" * 40
RUN_ID = "123"
RUN_URL = "https://github.com/example/repo/actions/runs/123"

JUNIT = """<?xml version="1.0" encoding="utf-8"?>
<testsuites><testsuite name="pytest" timestamp="2026-12-13T03:17:15.000000+00:00">
  <testcase classname="backend.tests.test_airlines" name="test_list_airlines" time="0.018"/>
  <testcase classname="tests.security.test_dast" name="test_probe[sql]" time="0.2"/>
  <testcase classname="tests.api.test_x" name="test_broken" time="0.1"><failure message="assert 1 == 2">trace</failure></testcase>
  <testcase classname="tests.unit.test_y" name="test_later" time="0"><skipped message="not ready"/></testcase>
</testsuite></testsuites>
"""

PLAYWRIGHT = {
    "suites": [
        {
            "title": "telecom_e2e.spec.ts",
            "file": "telecom_e2e.spec.ts",
            "specs": [
                {
                    "title": "TC-1 passes",
                    "file": "telecom_e2e.spec.ts",
                    "line": 10,
                    "tests": [
                        {
                            "status": "expected",
                            "expectedStatus": "passed",
                            "results": [
                                {
                                    "status": "passed",
                                    "retry": 0,
                                    "duration": 1500,
                                    "startTime": "2026-12-13T03:20:00.000Z",
                                }
                            ],
                        }
                    ],
                },
                {
                    "title": "TC-2 flaky",
                    "file": "telecom_e2e.spec.ts",
                    "line": 20,
                    "tests": [
                        {
                            "status": "flaky",
                            "results": [
                                {"status": "failed", "duration": 900, "startTime": "2026-12-13T03:20:01.000Z"},
                                {"status": "passed", "duration": 800, "startTime": "2026-12-13T03:20:03.000Z"},
                            ],
                        }
                    ],
                },
            ],
            "suites": [
                {
                    "title": "nested",
                    "specs": [
                        {
                            "title": "TC-3 fails",
                            "file": "telecom_e2e.spec.ts",
                            "line": 30,
                            "tests": [
                                {
                                    "status": "unexpected",
                                    "results": [
                                        {
                                            "status": "failed",
                                            "duration": 100,
                                            "startTime": "2026-12-13T03:20:05.000Z",
                                            "error": {"message": "locator not found"},
                                        }
                                    ],
                                }
                            ],
                        }
                    ],
                }
            ],
        }
    ]
}


@pytest.fixture()
def reports(tmp_path):
    junit = tmp_path / "pytest-report.xml"
    junit.write_text(JUNIT, encoding="utf-8")
    pw = tmp_path / "playwright-report.json"
    pw.write_text(json.dumps(PLAYWRIGHT), encoding="utf-8")
    return junit, pw


def _common(previous=None):
    return {"revision": SHA, "run_id": RUN_ID, "previous": previous or {}}


def test_junit_statuses_durations_and_ids(reports):
    records = snap.parse_junit(reports[0], **_common())
    by_id = {r["test_id"]: r for r in records}
    assert list(by_id) == [
        "pytest::backend.tests.test_airlines::test_list_airlines",
        "pytest::tests.security.test_dast::test_probe[sql]",
        "pytest::tests.api.test_x::test_broken",
        "pytest::tests.unit.test_y::test_later",
    ]
    assert by_id["pytest::backend.tests.test_airlines::test_list_airlines"]["status"] == "PASS"
    assert by_id["pytest::backend.tests.test_airlines::test_list_airlines"]["duration"] == 0.018
    assert by_id["pytest::backend.tests.test_airlines::test_list_airlines"]["domain"] == "airline"
    assert by_id["pytest::tests.security.test_dast::test_probe[sql]"]["layer"] == "SECURITY"
    broken = by_id["pytest::tests.api.test_x::test_broken"]
    assert broken["status"] == "FAIL" and "raw diagnostic retained" in broken["failure_reason"]
    assert by_id["pytest::tests.unit.test_y::test_later"]["status"] == "SKIPPED"
    assert all(r["commit_sha"] == SHA for r in records)


def test_playwright_flaky_and_failure_are_explicit(reports):
    records = snap.parse_playwright(reports[1], run_url=RUN_URL, **_common())
    by_id = {r["test_id"]: r for r in records}
    assert set(by_id) == {
        "playwright::telecom_e2e.spec.ts:10::TC-1 passes",
        "playwright::telecom_e2e.spec.ts:20::TC-2 flaky",
        "playwright::telecom_e2e.spec.ts:30::TC-3 fails",
    }
    flaky = by_id["playwright::telecom_e2e.spec.ts:20::TC-2 flaky"]
    assert flaky["status"] == "FAIL" and "(flaky)" in flaky["actual"] and flaky["duration"] == 0.8
    failed = by_id["playwright::telecom_e2e.spec.ts:30::TC-3 fails"]
    assert failed["status"] == "FAIL" and "Missing or inconsistent" in failed["failure_reason"]
    assert all(r["layer"] == "UI_E2E" and r["domain"] == "telecom" for r in records)


def test_previous_labels_are_kept_stable(reports):
    tid = "pytest::backend.tests.test_airlines::test_list_airlines"
    previous = {tid: {"domain": "airline", "layer": "API", "feature": "Airline listing", "defect_id": "DEF-1"}}
    record = snap.parse_junit(reports[0], **_common(previous))[0]
    assert (record["layer"], record["feature"], record["defect_id"]) == ("API", "Airline listing", "DEF-1")


def test_snapshot_counts_and_round_trip_through_test_explorer_loader(reports, tmp_path, monkeypatch):
    common = _common()
    snapshot = snap.build_snapshot(
        snap.parse_junit(reports[0], **common),
        snap.parse_playwright(reports[1], run_url=RUN_URL, **common),
        revision=SHA,
        run_id=RUN_ID,
        run_url=RUN_URL,
    )
    assert snapshot["run_id"] == "RUN-CI-123-AAAAAAAA"
    assert (snapshot["total_tests"], snapshot["passed_tests"], snapshot["failed_tests"], snapshot["skipped_tests"]) == (
        7,
        3,
        3,
        1,
    )
    assert snapshot["source"]["flaky_playwright_cases"] == 1

    evidence_dir = tmp_path / ".qa" / "evidence"
    manifest_path = snap.write_snapshot(snapshot, evidence_dir)
    manifest = json.loads(manifest_path.read_text())
    assert "records" not in manifest
    assert manifest["records_file"] == ".qa/evidence/RUN-CI-123-AAAAAAAA.json.gz.b64"
    decoded = json.loads(gzip.decompress(base64.b64decode((tmp_path / manifest["records_file"]).read_text())))
    assert len(decoded["records"]) == 7

    from app.core import evidence_explorer

    monkeypatch.setattr(evidence_explorer, "_REPO_ROOT", tmp_path)
    run = evidence_explorer.get_all_runs()[0]
    assert (run["run_id"], run["total_tests"], run["failed"]) == ("RUN-CI-123-AAAAAAAA", 7, 3)


@pytest.mark.parametrize("revision", ["abc", "A" * 40, "g" * 40])
def test_rejects_invalid_revision(revision):
    record = {"test_id": "x", "status": "PASS", "duration": 0, "actual": "", "timestamp": None}
    with pytest.raises(snap.SnapshotError):
        snap.build_snapshot([record], [dict(record, test_id="y")], revision=revision, run_id=RUN_ID, run_url=RUN_URL)


def test_rejects_non_numeric_run_id():
    record = {"test_id": "x", "status": "PASS", "duration": 0, "actual": "", "timestamp": None}
    with pytest.raises(snap.SnapshotError):
        snap.build_snapshot([record], [dict(record, test_id="y")], revision=SHA, run_id="b1", run_url=RUN_URL)


def test_rejects_empty_or_duplicate_reports():
    record = {"test_id": "x", "status": "PASS", "duration": 0, "actual": "", "timestamp": None}
    with pytest.raises(snap.SnapshotError):
        snap.build_snapshot([record], [], revision=SHA, run_id=RUN_ID, run_url=RUN_URL)
    with pytest.raises(snap.SnapshotError):
        snap.build_snapshot([record], [dict(record)], revision=SHA, run_id=RUN_ID, run_url=RUN_URL)


def test_cli_fails_closed_on_missing_report(tmp_path, capsys):
    code = snap.main(
        [
            "--junit-xml",
            str(tmp_path / "missing.xml"),
            "--playwright-json",
            str(tmp_path / "x.json"),
            "--revision",
            SHA,
            "--run-id",
            RUN_ID,
            "--run-url",
            RUN_URL,
            "--output-dir",
            str(tmp_path / "out"),
        ]
    )
    assert code == 1 and "report not found" in capsys.readouterr().err
    assert not (tmp_path / "out").exists()


def test_cli_writes_snapshot(reports, tmp_path):
    out = tmp_path / "out"
    code = snap.main(
        [
            "--junit-xml",
            str(reports[0]),
            "--playwright-json",
            str(reports[1]),
            "--revision",
            SHA,
            "--run-id",
            RUN_ID,
            "--run-url",
            RUN_URL,
            "--output-dir",
            str(out),
        ]
    )
    assert code == 0 and (out / "latest_evidence.json").is_file()


@pytest.mark.parametrize(
    "overrides",
    [
        {"results": []},
        {"results": [{}]},
        {"expectedStatus": "failed"},
        {"results": [{"status": "failed", "retry": 0, "duration": 10}]},
        {"results": [{"status": "passed", "retry": 1, "duration": 10}]},
        {"results": [{"status": "passed", "retry": 0, "duration": 10}] * 2},
        {"results": [{"status": "passed", "retry": 0, "duration": 10, "errors": [{"message": "error"}]}]},
        {"results": [{"status": "passed", "retry": 0}]},
        {"results": [{"status": "passed", "retry": 0, "duration": -1}]},
    ],
)
def test_playwright_does_not_mark_unverified_attempt_pass(overrides, tmp_path):
    test = {
        "status": "expected",
        "expectedStatus": "passed",
        "results": [{"status": "passed", "retry": 0, "duration": 10}],
        **overrides,
    }
    path = tmp_path / "pw.json"
    path.write_text(
        json.dumps({"suites": [{"specs": [{"file": "x.spec.ts", "line": 1, "title": "x", "tests": [test]}]}]}),
        encoding="utf-8",
    )
    [record] = snap.parse_playwright(path, run_url=RUN_URL, **_common())
    assert record["status"] == "FAIL" and record["failure_reason"]


def test_actual_event_mapping_is_scoped_and_redacted(reports, tmp_path):
    records = snap.parse_junit(reports[0], **_common())
    identity = ["backend.tests.test_airlines", "test_list_airlines"]
    node = "backend/tests/test_airlines.py::test_list_airlines"
    source = {"path": "backend/tests/test_airlines.py", "line": 12}
    events = [
        {
            "event": "assertion_pass",
            "nodeid": node,
            "source": {"path": source["path"], "line": 14},
            "evaluated_explanation": "DO_NOT_PUBLISH_SECRET",
        },
        *[
            {
                "event": "stage",
                "nodeid": node,
                "junit_identity": identity,
                "stage": stage,
                "outcome": "passed",
                "source": source,
                "captured": {"log": {"bytes": 20, "text": "DO_NOT_PUBLISH_SECRET"}},
            }
            for stage in ("setup", "call", "teardown")
        ],
        {"event": "session_finish"},
    ]
    path = tmp_path / "events.jsonl"
    path.write_text("\n".join(json.dumps(event) for event in events))
    snap.attach_events(records, path, "pytest")
    assert records[0]["evidence_level"] == "pytest_execution_events"
    assert records[0]["semantic_proof_status"] == "unverified"
    assert records[0]["recorded_source"] == source
    assert any(item["kind"] == "assertion" and item["line"] == 14 for item in records[0]["proof_items"])
    assert "DO_NOT_PUBLISH_SECRET" not in json.dumps(records)
    assert all("evidence_events_sha256" not in r for r in records[1:])


def test_contradictory_or_missing_events_do_not_establish_proof(reports, tmp_path):
    records = snap.parse_junit(reports[0], **_common())
    path = tmp_path / "events.jsonl"
    events = [
        {
            "event": "stage",
            "nodeid": "x",
            "stage": "call",
            "outcome": "failed",
            "junit_identity": ["backend.tests.test_airlines", "test_list_airlines"],
        },
        {"event": "session_finish"},
    ]
    path.write_text("\n".join(json.dumps(event) for event in events))
    snap.attach_events(records, path, "pytest")
    assert records[0]["evidence_level"] == "runner_report"
    assert records[0]["semantic_proof_status"] == "unverified"
    assert "evidence_events_sha256" not in records[0]


def test_vitest_reports_have_distinct_stable_ids_and_no_fabricated_assertion_operands(reports, tmp_path):
    records = snap.parse_junit(reports[0], runner="vitest", **_common())
    assert records[0]["stable_test_id"].startswith("vitest::")
    path = tmp_path / "events.json"
    path.write_text(
        json.dumps(
            {
                "cases": [
                    {
                        "classname": "backend.tests.test_airlines",
                        "name": "test_list_airlines",
                        "file": "frontend/src/airlines.test.ts",
                        "line": 11,
                        "status": "passed",
                        "attempts": [{"state": "passed", "retryIndex": 0, "durationMs": 18}],
                        "errors": [],
                        "logs": [{"content": "UNSAFE_LOG_VALUE"}],
                    }
                ]
            }
        )
    )
    snap.attach_events(records, path, "vitest")
    assert records[0]["evidence_level"] == "vitest_runner_events"
    assert records[0]["semantic_proof_status"] == "unverified"
    assert records[0]["attempts"] == [{"retry": 0, "status": "passed", "duration_ms": 18}]
    assert not any("expected" in item or "actual" in item for item in records[0]["proof_items"])
    assert "UNSAFE_LOG_VALUE" not in json.dumps(records)


def test_required_proof_downgrades_runner_pass_and_no_product_failure_claim(reports):
    rows = snap.parse_junit(reports[0], **_common())
    assert rows[0]["status"] == "PASS"
    snap.require_runner_evidence(rows)
    assert rows[0]["status"] == "FAIL"
    assert rows[0]["evidence_gap"] is True
    assert "no product-failure conclusion" in rows[0]["failure_reason"]
    assert rows[2]["status"] == "FAIL" and not rows[2].get("evidence_gap")


def test_unknown_junit_child_or_missing_duration_is_not_pass(tmp_path):
    report = tmp_path / "unsafe.xml"
    report.write_text(
        '<testsuite><testcase classname="x" name="retry" time="1"><rerunFailure/></testcase><testcase classname="x" name="missing"/></testsuite>'
    )
    assert all(r["status"] == "FAIL" for r in snap.parse_junit(report, **_common()))


def test_public_snapshot_redacts_unsafe_source_identifier(reports):
    rows = snap.parse_junit(reports[0], **_common())
    secret_id = "pytest::example::test_token[password=DO_NOT_PUBLISH]"
    rows[0].update(test_id=secret_id, stable_test_id=secret_id, feature=secret_id, evidence=secret_id)
    snapshot = snap.build_snapshot(
        rows,
        snap.parse_playwright(reports[1], run_url=RUN_URL, **_common()),
        revision=SHA,
        run_id=RUN_ID,
        run_url=RUN_URL,
    )
    assert "DO_NOT_PUBLISH" not in json.dumps(snapshot)
    assert snapshot["records"][0]["test_id"].startswith("pytest::redacted-id-")


def test_runtime_comparison_retains_explicit_operator_and_observed_outcome():
    source = {"path": "tests/api/test_status.py", "line": 20}
    item = snap._synthetic_proof(12, 13, False, source)
    assert item["comparison"] == "typed_equality" and item["passed"] is False
    assert (item["expected"], item["actual"]) == ("12", "13")
    item = snap._http_status_proof(
        {"comparison": "native_http_status_equality", "expected": 200, "actual": 200, "passed": True, "source": source}
    )
    assert item["comparison"] == "native_http_status_equality" and item["passed"] is True
    assert snap._synthetic_proof(12, 12, True, {"path": source["path"]}) is None


@pytest.mark.parametrize(
    "runner", ["pytest", "http-pytest", "playwright", "vitest", "playwright-reporter-gap", "vitest-reporter-gap"]
)
def test_explicit_malformed_comparison_cannot_silently_disappear(runner, tmp_path):
    source = {"path": "tests/api/example.py", "line": 12}
    actual_runner = "pytest" if runner == "http-pytest" else runner.split("-reporter-gap")[0]
    record = {
        "status": "PASS",
        "_event_key": ("suite", "case"),
        "attempts": [{"retry": 0, "status": "passed", "duration_ms": 10}],
    }
    good = {"expected": 12, "actual": 12, "passed": True, "source": source}
    path = tmp_path / "events.json"
    if actual_runner == "pytest":
        stages = [
            {
                "event": "stage",
                "nodeid": "node",
                "junit_identity": ["suite", "case"],
                "stage": v,
                "outcome": "passed",
                "source": source,
            }
            for v in ("setup", "call", "teardown")
        ]
        valid = {**good, "event": "synthetic_comparison", "nodeid": "node", "comparison": "typed_equality"}
        invalid = {**valid, "comparison": "unsupported", "actual": "PRIVATE_SENTINEL"}
        if runner == "http-pytest":
            invalid.update(event="http_status_comparison", comparison="native_http_status_equality")
        path.write_text("\n".join(json.dumps(item) for item in [*stages, valid, invalid, {"event": "session_finish"}]))
    elif actual_runner == "playwright":
        valid = {
            "category": "expect",
            "outcome": "completed",
            "source": source,
            "synthetic_equality": {"kind": "synthetic_equality", "matcher": "toBe", "outcome": "passed", **good},
        }
        invalid = {
            **valid,
            "synthetic_equality": {
                **valid["synthetic_equality"],
                "matcher": "unsupported",
                "actual": "PRIVATE_SENTINEL",
            },
        }
        if runner == "playwright-reporter-gap":
            invalid = {**valid, "synthetic_equality": None, "synthetic_equality_gap": True}
        normal = {**valid, "synthetic_equality": None}
        path.write_text(
            json.dumps(
                {
                    "cases": [
                        {
                            "test_id": "suite",
                            "project": "case",
                            "retry": 0,
                            "status": "passed",
                            "duration_ms": 10,
                            "source": source,
                            "steps": [valid, invalid, normal],
                        }
                    ]
                }
            )
        )
    else:
        valid = {"expected": 12, "actual": 12, "passed": True, "line": 12, "attemptIndex": 0}
        candidates = [valid, {**valid, "actual": "PRIVATE_SENTINEL", "line": None}]
        event = {
            "classname": "suite",
            "name": "case",
            "file": "frontend/src/test/example.test.ts",
            "line": 12,
            "status": "passed",
            "attempts": [{"state": "passed", "retryIndex": 0, "durationMs": 10}],
            "syntheticComparisons": candidates,
        }
        if runner == "vitest-reporter-gap":
            event.update(syntheticComparisons=[valid], comparisonEvidenceGaps=1)
        path.write_text(json.dumps({"cases": [event]}))
    snap.attach_events([record], path, actual_runner)
    assert any(
        item.get("comparison") == "typed_equality" and item.get("passed") is True for item in record["proof_items"]
    )
    assert sum(item["kind"] == "coverage_notice" for item in record["proof_items"]) == 1
    assert "PRIVATE_SENTINEL" not in json.dumps(record)


@pytest.mark.parametrize("variant", ["valid", "missing", "duplicate", "wrong_case", "unsafe_identity", "unsafe_status"])
def test_authorization_observation_is_exact_case_bound_and_redacted(variant, tmp_path):
    import xml.etree.ElementTree as ET

    name = "test_authz_matrix[edge|GET /health|anonymous]"
    klass = "tests.security.test_authz_matrix"
    source = {"path": "tests/security/test_authz_matrix.py", "line": 521}
    payload = {
        "schema_version": 1,
        "fixture": "synthetic_authz_matrix",
        "mode": "edge",
        "route_template": "GET /health",
        "identity_label": "anonymous",
        "http_status": 200,
        "edge_not_found_shape": None,
        "expected_allowed": True,
        "observed_not_denied": True,
        "source": source,
    }
    if variant == "wrong_case":
        payload["route_template"] = "GET /other"
    if variant == "unsafe_identity":
        payload["identity_label"] = "PRIVATE_SENTINEL"
    if variant == "unsafe_status":
        payload["http_status"] = "PRIVATE_SENTINEL"
    suite = ET.Element("testsuite")
    case = ET.SubElement(suite, "testcase", classname=klass, name=name, time="0.01")
    properties = ET.SubElement(case, "properties")
    if variant != "missing":
        ET.SubElement(properties, "property", name="qa_authz_observation_v1", value=json.dumps(payload))
    if variant == "duplicate":
        ET.SubElement(properties, "property", name="qa_authz_observation_v1", value=json.dumps(payload))
    report = tmp_path / "authz.xml"
    ET.ElementTree(suite).write(report)
    rows = snap.parse_junit(report, **_common())
    stages = [
        {
            "event": "stage",
            "nodeid": "native-node",
            "junit_identity": [klass, name],
            "stage": v,
            "outcome": "passed",
            "source": source,
        }
        for v in ("setup", "call", "teardown")
    ]
    events = tmp_path / "authz.jsonl"
    events.write_text("\n".join(json.dumps(e) for e in [*stages, {"event": "session_finish"}]))
    snap.attach_events(rows, events, "pytest")
    proof = rows[0]["proof_items"]
    if variant == "valid":
        assert any(
            "HTTP 200" in item["description"]
            and "not independently verified" in item["description"]
            and item.get("line") == 521
            for item in proof
        )
    else:
        assert any(item["kind"] == "coverage_notice" for item in proof)
    assert "PRIVATE_SENTINEL" not in json.dumps(rows)
    assert rows[0]["semantic_proof_status"] == "unverified"  # observation alone is not a verified comparison


@pytest.mark.parametrize(
    ("prev_domain", "path", "feature", "expected"),
    [
        # Stray domain on a shared-code test: the path decides (platform).
        ("healthcare", "backend.tests.test_health", "Health Check", "platform"),
        ("ecommerce", "tests.ai.test_production_rag", "Rag Pipeline Load Domain Knowledge", "platform"),
        # A real domain word in the path or the name keeps the earlier label.
        ("healthcare", "tests.api.test_healthcare_typed_times", "Typed Times", "healthcare"),
        ("telecom", "tests.unit.test_shared", "Telecom Rating Rules", "telecom"),
        # Earlier labels that the path does not contradict are never changed.
        ("fintech", "tests.api.test_payments", "Payment Cash Success", "fintech"),
        ("platform", "backend.tests.test_health", "Health Check", "platform"),
    ],
)
def test_stray_domain_labels_on_shared_code_tests_are_corrected(prev_domain, path, feature, expected):
    assert snap._labels({"domain": prev_domain}, path, feature)["domain"] == expected
