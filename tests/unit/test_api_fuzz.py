"""Unit tests for the schema-based API fuzz gate (qa-engine/api_fuzz.py)."""

import json
from pathlib import Path

import pytest

import api_fuzz as af

REPO_ROOT = Path(__file__).resolve().parents[2]


def _run_report(failures, errors=None):
    return {
        "seed": 123,
        "complete": True,
        "operations": {"total": 3, "selected": 3, "tested": 3},
        "test_cases": {"generated": 40},
        "failures": failures,
        "errors": errors or [],
    }


SERVER_ERROR = {
    "code": "ST101",
    "title": "Server error",
    "severity": "critical",
    "operations": ["GET /a", "POST /b"],
}
KNOWN = {"ST101::GET /a": {"code": "ST101", "operation": "GET /a", "reason": "documented"}}


def _write(path: Path, data) -> Path:
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


# --- target safety --------------------------------------------------------


@pytest.mark.parametrize("url", ["http://127.0.0.1:8000", "http://localhost:8000/", "http://[::1]:9"])
def test_loopback_base_urls_are_allowed(url):
    assert af.validate_base_url(url) == url.rstrip("/")


@pytest.mark.parametrize(
    "url",
    [
        "https://qa-intelligence-hub-flax.vercel.app",
        "http://10.0.0.5:8000",
        "ftp://127.0.0.1",
        "127.0.0.1:8000",
        "http://localhost.evil.example",
    ],
)
def test_non_loopback_or_malformed_base_urls_are_refused(url, monkeypatch):
    monkeypatch.delenv("API_FUZZ_ALLOWED_HOSTS", raising=False)
    with pytest.raises(af.FuzzConfigError):
        af.validate_base_url(url)


def test_allowed_hosts_can_be_extended_explicitly(monkeypatch):
    monkeypatch.setenv("API_FUZZ_ALLOWED_HOSTS", " api , other ")
    assert af.validate_base_url("http://api:8000") == "http://api:8000"


# --- command line ---------------------------------------------------------


def test_build_command_is_deterministic_by_default_and_excludes_operations(tmp_path):
    config = af.load_config(af.DEFAULT_CONFIG)
    cmd = af.build_command(config, "http://127.0.0.1:8000", "tok", tmp_path)
    assert cmd[cmd.index("run") + 1] == "http://127.0.0.1:8000/openapi.json"
    assert "--generation-deterministic" in cmd and "--seed" not in cmd
    assert cmd[cmd.index("--checks") + 1] == ",".join(config["checks"])
    excluded = [cmd[i + 1] for i, arg in enumerate(cmd) if arg == "--exclude-path"]
    assert excluded == [e["path"] for e in config["excluded_operations"]]
    assert cmd[cmd.index("--report-json-path") + 1] == str(tmp_path / af.RUN_REPORT_NAME)


def test_build_command_with_seed_explores_randomly(tmp_path):
    config = af.load_config(af.DEFAULT_CONFIG)
    cmd = af.build_command(config, "http://127.0.0.1:8000", "tok", tmp_path, seed=42)
    assert cmd[cmd.index("--seed") + 1] == "42"
    assert "--generation-deterministic" not in cmd


def test_committed_config_never_fuzzes_the_expensive_operations():
    config = af.load_config(af.DEFAULT_CONFIG)
    excluded = {e["path"] for e in config["excluded_operations"]}
    assert {"/qa/orchestrator/run", "/qa/performance/stress-test"} <= excluded
    assert "not_a_server_error" in config["checks"]
    assert "response_schema_conformance" in config["checks"]


def test_config_without_reason_for_exclusion_is_rejected(tmp_path):
    config = json.loads(af.DEFAULT_CONFIG.read_text(encoding="utf-8"))
    config["excluded_operations"] = [{"path": "/x"}]
    with pytest.raises(af.FuzzConfigError, match="reason"):
        af.load_config(_write(tmp_path / "c.json", config))


# --- report ---------------------------------------------------------------


def test_findings_are_one_per_code_and_operation():
    findings = af.findings_from_report(_run_report([SERVER_ERROR]))
    assert [f.id for f in findings] == ["ST101::GET /a", "ST101::POST /b"]


def test_classify_splits_new_known_and_not_reproduced():
    known = dict(KNOWN, **{"ST108::GET /gone": {"reason": "fixed"}})
    new, matched, resolved = af.classify(af.findings_from_report(_run_report([SERVER_ERROR])), known)
    assert [f.id for f in new] == ["ST101::POST /b"]
    assert [f.id for f in matched] == ["ST101::GET /a"]
    assert resolved == ["ST108::GET /gone"]


def test_report_fails_only_on_new_findings(tmp_path):
    report = _write(tmp_path / "run.json", _run_report([SERVER_ERROR]))
    known = _write(tmp_path / "known.json", {"known_issues": [KNOWN["ST101::GET /a"]]})
    out_json, out_md = tmp_path / "s.json", tmp_path / "s.md"
    code = af.main(
        [
            "report",
            "--run-report",
            str(report),
            "--known-issues",
            str(known),
            "--output-json",
            str(out_json),
            "--output-markdown",
            str(out_md),
        ]
    )
    summary = json.loads(out_json.read_text(encoding="utf-8"))
    assert code == 1
    assert summary["status"] == "fail"
    assert [f["id"] for f in summary["new_findings"]] == ["ST101::POST /b"]
    assert summary["seed"] is None  # deterministic run
    assert "`POST /b`" in out_md.read_text(encoding="utf-8")


def test_report_passes_when_every_finding_is_known(tmp_path):
    failure = dict(SERVER_ERROR, operations=["GET /a"])
    report = _write(tmp_path / "run.json", _run_report([failure]))
    _write(tmp_path / af.GENERATION_NAME, {"seed": 7})
    known = _write(tmp_path / "known.json", {"known_issues": [KNOWN["ST101::GET /a"]]})
    out_json = tmp_path / "s.json"
    assert (
        af.main(["report", "--run-report", str(report), "--known-issues", str(known), "--output-json", str(out_json)])
        == 0
    )
    assert json.loads(out_json.read_text(encoding="utf-8"))["seed"] == 7


def test_run_errors_fail_the_report_even_without_findings(tmp_path):
    report = _write(tmp_path / "run.json", _run_report([], errors=[{"message": "schema load failed"}]))
    known = _write(tmp_path / "known.json", {"known_issues": []})
    assert af.main(["report", "--run-report", str(report), "--known-issues", str(known)]) == 1


@pytest.mark.parametrize(
    "payload",
    [{"not": "a report"}, ["list"]],
)
def test_bad_run_report_is_exit_2(tmp_path, payload):
    report = _write(tmp_path / "run.json", payload)
    known = _write(tmp_path / "known.json", {"known_issues": []})
    assert af.main(["report", "--run-report", str(report), "--known-issues", str(known)]) == 2


def test_known_issue_without_reason_is_rejected(tmp_path):
    known = _write(tmp_path / "known.json", {"known_issues": [{"code": "ST101", "operation": "GET /a"}]})
    with pytest.raises(af.FuzzConfigError, match="reason"):
        af.load_known_issues(known)


def test_committed_known_issue_list_is_valid_and_points_at_real_operations():
    known = af.load_known_issues(af.DEFAULT_KNOWN_ISSUES)
    baseline = json.loads((REPO_ROOT / ".qa" / "openapi-baseline.json").read_text(encoding="utf-8"))
    operations = {f"{method.upper()} {path}" for path, item in baseline["paths"].items() for method in item}
    stale = [key for key, entry in known.items() if entry["operation"] not in operations]
    assert stale == [], f"known issues for operations not in the OpenAPI baseline: {stale}"
