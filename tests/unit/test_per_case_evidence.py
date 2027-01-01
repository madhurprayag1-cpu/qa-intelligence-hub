import copy
import json
from pathlib import Path

import pytest

from per_case_evidence import EvidenceError, main, make_manifest

PROVENANCE = dict(revision="a" * 40, run_id="12", run_attempt="1", job="backend")
XML = b'<testsuites><testsuite tests="1" failures="0" errors="0" skipped="0"><testcase classname="tests.unit.test_x" name="test_one" time="0.01"/></testsuite></testsuites>'


def pw():
    return {
        "errors": [],
        "suites": [
            {
                "title": "tests/ui/x.spec.ts",
                "file": "tests/ui/x.spec.ts",
                "specs": [
                    {
                        "id": "id-one",
                        "title": "checks actual state",
                        "ok": True,
                        "tests": [
                            {
                                "projectName": "chromium",
                                "expectedStatus": "passed",
                                "status": "expected",
                                "results": [{"retry": 0, "status": "passed", "duration": 10, "errors": []}],
                            }
                        ],
                    }
                ],
            }
        ],
        "stats": {"expected": 1, "unexpected": 0, "flaky": 0, "skipped": 0},
    }


def manifest(report, runner="pytest", project=None):
    return make_manifest(report, runner=runner, project=project, **PROVENANCE)


def test_junit_individual_case_and_digest():
    actual = manifest(XML)
    assert actual["passed"] == 1
    assert actual["cases"] == [
        {"identity": ["tests.unit.test_x", "test_one"], "status": "PASS", "duration_seconds": 0.01}
    ]
    assert actual["evidence_level"] == "runner_report"
    assert len(actual["report_sha256"]) == 64
    assert manifest(XML, "vitest")["runner"] == "vitest"


@pytest.mark.parametrize(
    "raw",
    [
        XML.replace(b'tests="1"', b'tests="2"'),
        XML.replace(b"/>", b"><failure/></testcase>", 1),
        XML.replace(b"/>", b"><skipped/></testcase>", 1),
        XML.replace(b'time="0.01"', b'time="NaN"'),
        XML.replace(b'name="test_one"', b'name=""'),
        XML.replace(b'tests="1"', b'tests="0"').replace(
            b'<testcase classname="tests.unit.test_x" name="test_one" time="0.01"/>', b""
        ),
        XML.replace(b'tests="1"', b'tests="2"').replace(
            b"</testsuite>", b'<testcase classname="tests.unit.test_x" name="test_one" time="0.01"/></testsuite>'
        ),
    ],
)
def test_junit_rejects_nonpass_or_malformed_evidence(raw):
    with pytest.raises(EvidenceError):
        manifest(raw)


def test_playwright_evidence_uses_project_and_spec_identity():
    actual = manifest(json.dumps(pw()).encode(), "playwright", "chromium")
    assert actual["passed"] == 1
    assert actual["cases"][0]["identity"][:3] == ["tests/ui/x.spec.ts", "chromium", "id-one"]


@pytest.mark.parametrize(
    "mutation",
    [
        "empty",
        "retry",
        "flaky",
        "expected_fail",
        "wrong_result",
        "wrong_project",
        "duplicate",
        "wrong_stats",
        "global_error",
    ],
)
def test_playwright_rejects_false_pass(mutation):
    report = pw()
    spec = report["suites"][0]["specs"][0]
    item = spec["tests"][0]
    if mutation == "empty":
        item["results"] = []
    elif mutation == "retry":
        item["results"].append(copy.deepcopy(item["results"][0]))
    elif mutation == "flaky":
        item["status"] = "flaky"
    elif mutation == "expected_fail":
        item["expectedStatus"] = "failed"
    elif mutation == "wrong_result":
        item["results"][0]["status"] = "failed"
    elif mutation == "wrong_project":
        item["projectName"] = "webkit"
    elif mutation == "duplicate":
        spec["tests"].append(copy.deepcopy(item))
        report["stats"]["expected"] = 2
    elif mutation == "wrong_stats":
        report["stats"]["expected"] = 2
    elif mutation == "global_error":
        report["errors"] = [{"message": "synthetic error"}]
    with pytest.raises(EvidenceError):
        manifest(json.dumps(report).encode(), "playwright", "chromium")


def test_manifest_verify_rejects_mutation_and_wrong_provenance(tmp_path: Path, monkeypatch):
    report = tmp_path / "report.xml"
    out = tmp_path / "manifest.json"
    report.write_bytes(XML)
    events = tmp_path / "events.jsonl"
    event_rows = [
        dict(
            sequence=i + 1,
            event="stage",
            junit_identity=["tests.unit.test_x", "test_one"],
            stage=stage,
            outcome="passed",
            source={"path": "tests/unit/test_x.py", "line": 1},
            assertion_pass_events_since_previous_stage=0,
        )
        for i, stage in enumerate(("setup", "call", "teardown"))
    ]
    event_rows.append(dict(sequence=4, event="session_finish", exitstatus=0, stage_reports=3))
    events.write_text("\n".join(json.dumps(row) for row in event_rows) + "\n")
    monkeypatch.setattr(
        "per_case_evidence.subprocess.check_output", lambda *args, **kwargs: PROVENANCE["revision"] + "\n"
    )
    args = [
        "--runner",
        "pytest",
        "--report",
        str(report),
        "--manifest",
        str(out),
        "--events",
        str(events),
        "--revision",
        PROVENANCE["revision"],
        "--run-id",
        "12",
        "--run-attempt",
        "1",
        "--job",
        "backend",
    ]
    assert main(["build", *args]) == 0
    assert main(["verify", *args]) == 0
    event_rows[1]["source"]["line"] = None
    events.write_text("\n".join(json.dumps(row) for row in event_rows) + "\n")
    assert main(["build", *args]) == 1
    event_rows[1]["source"]["line"] = 1
    events.write_text("\n".join(json.dumps(row) for row in event_rows) + "\n")
    wrong = args.copy()
    wrong[wrong.index("--run-attempt") + 1] = "2"
    assert main(["verify", *wrong]) == 1
    report.write_bytes(XML.replace(b"0.01", b"0.02"))
    assert main(["verify", *args]) == 1
