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
                            "results": [
                                {"status": "passed", "duration": 1500, "startTime": "2026-12-13T03:20:00.000Z"}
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
    assert broken["status"] == "FAIL" and broken["failure_reason"] == "assert 1 == 2"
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
    assert flaky["status"] == "PASS" and "(flaky)" in flaky["actual"] and flaky["duration"] == 0.8
    failed = by_id["playwright::telecom_e2e.spec.ts:30::TC-3 fails"]
    assert failed["status"] == "FAIL" and failed["failure_reason"] == "locator not found"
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
        4,
        2,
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
    assert (run["run_id"], run["total_tests"], run["failed"]) == ("RUN-CI-123-AAAAAAAA", 7, 2)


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
