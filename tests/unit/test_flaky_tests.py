"""Unit tests for flaky test detection and the quarantine registry."""

import json
import sys
from datetime import date
from pathlib import Path

import pytest

_REPO_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_REPO_ROOT / "qa-engine") not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT / "qa-engine"))

import flaky_tests as ft
from cli_gate import run_cli
from quality_gate import PRESET_POLICIES, QualityGateInput, evaluate_policy_gate, parse_playwright_json

TODAY = date(2026, 12, 13)
SHA_A = "a" * 40
SHA_B = "b" * 40


# ----------------------------------------------------------------- fixtures --
def playwright_report(statuses):
    """Minimal Playwright JSON report shape: file suite > describe suite > specs."""
    specs = [
        {
            "title": title,
            "file": "checkout.spec.ts",
            "line": i + 3,
            "tests": [{"projectName": "chromium", "status": status, "results": [{}]}],
        }
        for i, (title, status) in enumerate(statuses.items())
    ]
    stats = {k: sum(s == k for s in statuses.values()) for k in ("expected", "unexpected", "flaky", "skipped")}
    return {
        "stats": stats,
        "suites": [
            {
                "title": "checkout.spec.ts",
                "file": "checkout.spec.ts",
                "specs": [],
                "suites": [{"title": "Checkout", "file": "checkout.spec.ts", "specs": specs, "suites": []}],
            }
        ],
    }


PW_ID = "playwright::checkout.spec.ts::[chromium] > Checkout > {}"

JUNIT = """<?xml version="1.0"?>
<testsuites><testsuite name="pytest" tests="3" failures="1" errors="0" skipped="1">
  <testcase classname="tests.api.test_payments" name="test_pay"/>
  <testcase classname="tests.api.test_payments" name="test_refund"><failure message="boom"/></testcase>
  <testcase classname="tests.api.test_payments" name="test_skip"><skipped/></testcase>
</testsuite></testsuites>"""


def entry(**overrides):
    base = {
        "test_id": PW_ID.format("pays by card"),
        "owner": "qa-team",
        "issue": "https://github.com/example/repo/issues/1",
        "reason": "Animation timing race in card form",
        "priority": "P2",
        "added": "2026-12-01",
        "expires": "2027-01-15",
    }
    base.update(overrides)
    return base


def registry(*entries):
    return {"schema_version": 1, "entries": list(entries)}


def run_with(results, revision=SHA_A, run_id="1", attempt=1):
    return ft.build_run(
        results, revision=revision, run_id=run_id, attempt=attempt, recorded_at="2026-12-13T00:00:00+00:00"
    )


# ------------------------------------------------------------------ parsing --
def test_playwright_results_map_statuses_and_build_stable_ids():
    results = ft.playwright_results(
        playwright_report(
            {"pays by card": "flaky", "shows total": "expected", "applies coupon": "unexpected", "gift": "skipped"}
        )
    )
    assert results == {
        PW_ID.format("pays by card"): ft.FLAKY,
        PW_ID.format("shows total"): ft.PASS,
        PW_ID.format("applies coupon"): ft.FAIL,
        PW_ID.format("gift"): ft.SKIPPED,
    }
    # The id carries no line number, so it survives edits elsewhere in the file.
    assert all(":3" not in t and ":4" not in t for t in results)


def test_same_file_name_in_different_folders_gets_different_ids():
    report = {
        "suites": [
            {
                "title": "checkout.spec.ts",
                "file": "checkout.spec.ts",
                "specs": [{"title": "pays", "tests": [{"status": "expected"}]}],
                "suites": [],
            },
            {
                "title": "web/checkout.spec.ts",
                "file": "web/checkout.spec.ts",
                "specs": [{"title": "pays", "tests": [{"status": "flaky"}]}],
                "suites": [],
            },
        ]
    }
    assert ft.playwright_results(report) == {
        "playwright::checkout.spec.ts::pays": ft.PASS,
        "playwright::web/checkout.spec.ts::pays": ft.FLAKY,
    }


def test_junit_results_classify_pass_fail_skip(tmp_path):
    path = tmp_path / "junit.xml"
    path.write_text(JUNIT, encoding="utf-8")
    assert ft.junit_results(path) == {
        "pytest::tests.api.test_payments::test_pay": ft.PASS,
        "pytest::tests.api.test_payments::test_refund": ft.FAIL,
        "pytest::tests.api.test_payments::test_skip": ft.SKIPPED,
    }


def test_parse_playwright_json_names_the_flaky_tests(tmp_path):
    path = tmp_path / "pw.json"
    path.write_text(json.dumps(playwright_report({"pays by card": "flaky", "ok": "expected"})), encoding="utf-8")
    gate_input = parse_playwright_json(str(path))
    assert gate_input.flaky_tests == 1
    assert gate_input.flaky_test_ids == [PW_ID.format("pays by card")]


# ------------------------------------------------------------------ history --
def test_merge_run_replaces_same_attempt_and_keeps_window():
    history = ft.empty_history(window=3)
    for i in range(5):
        history = ft.merge_run(history, run_with({"t": ft.PASS}, run_id=str(i)))
    history = ft.merge_run(history, run_with({"t": ft.FAIL}, run_id="4"))
    assert [r["run_id"] for r in history["runs"]] == ["2", "3", "4"]
    assert history["runs"][-1]["results"] == {"t": ft.FAIL}


def test_build_run_rejects_invalid_attempt():
    with pytest.raises(ft.FlakyDataError):
        ft.build_run({"t": ft.PASS}, revision=SHA_A, run_id="1", attempt=0)


def test_load_history_rejects_unknown_format(tmp_path):
    path = tmp_path / "history.json"
    path.write_text(json.dumps({"schema_version": 99, "runs": []}), encoding="utf-8")
    with pytest.raises(ft.FlakyDataError):
        ft.load_history(path)


# ----------------------------------------------------------------- analysis --
def test_retry_pass_is_flaky():
    history = ft.merge_run(ft.empty_history(), run_with({"t": ft.FLAKY}))
    [stats] = ft.flaky_tests(history)
    assert stats.retry_flakes == 1 and stats.flake_rate == 1.0


def test_pass_and_fail_on_same_revision_is_a_flip():
    history = ft.empty_history()
    history = ft.merge_run(history, run_with({"t": ft.FAIL}, attempt=1))
    history = ft.merge_run(history, run_with({"t": ft.PASS}, attempt=2))
    [stats] = ft.flaky_tests(history)
    assert stats.flipped_revisions == [SHA_A]
    assert stats.failures == 1 and stats.runs == 2 and stats.flake_rate == 0.5


def test_failure_on_a_new_revision_is_not_called_flaky():
    history = ft.empty_history()
    history = ft.merge_run(history, run_with({"t": ft.PASS}, revision=SHA_A, run_id="1"))
    history = ft.merge_run(history, run_with({"t": ft.FAIL}, revision=SHA_B, run_id="2"))
    assert ft.flaky_tests(history) == []
    assert ft.analyze(history)["t"].failures == 1


def test_skipped_results_are_ignored():
    history = ft.merge_run(ft.empty_history(), run_with({"t": ft.SKIPPED}))
    assert ft.analyze(history) == {}


# --------------------------------------------------------------- quarantine --
def test_valid_entry_is_active():
    check = ft.validate_quarantine(registry(entry()), TODAY)
    assert check.errors == [] and list(check.active) == [PW_ID.format("pays by card")]


@pytest.mark.parametrize(
    "bad, message",
    [
        ({"owner": ""}, "missing owner"),
        ({"issue": None}, "missing issue"),
        ({"owner": ["qa-team"]}, "missing owner"),
        ({"reason": {"text": "x"}}, "missing reason"),
        ({"priority": "P1"}, "cannot be quarantined"),
        ({"priority": "P0"}, "cannot be quarantined"),
        ({"expires": "2026-12-12"}, "expired on 2026-12-12"),
        ({"expires": "2027-06-01"}, "longer than 90 days"),
        ({"expires": "2026-11-01"}, "expires before it was added"),
        ({"added": "13/12/2026"}, "not an ISO date"),
        ({"added": "2027-01-10", "expires": "2027-03-01"}, "is in the future"),
    ],
)
def test_invalid_entries_are_rejected_and_not_active(bad, message):
    check = ft.validate_quarantine(registry(entry(**bad)), TODAY)
    assert check.active == {}
    assert any(message in e for e in check.errors), check.errors


def test_duplicate_entries_are_rejected():
    check = ft.validate_quarantine(registry(entry(), entry()), TODAY)
    assert any("duplicate test_id" in e for e in check.errors)


def test_missing_registry_fails_closed(tmp_path):
    check = ft.load_quarantine(tmp_path / "absent.json")
    assert check.active == {} and "not found" in check.errors[0]


def test_bad_schema_is_an_error():
    assert ft.validate_quarantine({"entries": []}, TODAY).errors


def test_committed_registry_is_valid():
    check = ft.load_quarantine(_REPO_ROOT / ".qa" / "quarantine.json")
    assert check.errors == []


# ------------------------------------------------------------------- report --
def test_report_flags_unowned_flakes_and_stale_quarantine():
    history = ft.merge_run(ft.empty_history(), run_with({"new-flake": ft.FLAKY, PW_ID.format("pays by card"): ft.PASS}))
    report = ft.build_report(history, ft.validate_quarantine(registry(entry()), TODAY))
    assert report["unquarantined_flaky_tests"] == ["new-flake"]
    assert report["quarantined_not_flaky"] == [PW_ID.format("pays by card")]
    markdown = ft.report_markdown(report)
    assert "`new-flake`" in markdown and "have no owner" in markdown


def test_cli_record_and_report(tmp_path):
    pw = tmp_path / "pw.json"
    pw.write_text(json.dumps(playwright_report({"pays by card": "flaky"})), encoding="utf-8")
    history = tmp_path / "h" / "history.json"
    quarantine = tmp_path / "q.json"
    quarantine.write_text(json.dumps(registry()), encoding="utf-8")
    assert (
        ft.main(
            [
                "record",
                "--history",
                str(history),
                "--playwright-json",
                str(pw),
                "--revision",
                SHA_A,
                "--run-id",
                "7",
                "--attempt",
                "1",
            ]
        )
        == 0
    )
    out = tmp_path / "report.json"
    assert (
        ft.main(["report", "--history", str(history), "--quarantine", str(quarantine), "--output-json", str(out)]) == 0
    )
    assert json.loads(out.read_text())["unquarantined_flaky_tests"] == [PW_ID.format("pays by card")]


def test_cli_record_without_reports_leaves_history_unchanged(tmp_path):
    history = tmp_path / "history.json"
    assert (
        ft.main(
            [
                "record",
                "--history",
                str(history),
                "--junit-xml",
                str(tmp_path / "none.xml"),
                "--revision",
                SHA_A,
                "--run-id",
                "1",
            ]
        )
        == 1
    )
    assert not history.exists()


def write_history(tmp_path, *runs):
    history = ft.empty_history()
    for run in runs:
        history = ft.merge_run(history, run)
    path = tmp_path / "history.json"
    path.write_text(json.dumps(history), encoding="utf-8")
    return path


def test_check_fails_when_a_rerun_of_the_same_revision_flips():
    # Attempt 1 failed, "Re-run failed jobs" passed: CI is green, but the test is flaky.
    history_runs = [run_with({"t": ft.FAIL}, attempt=1), run_with({"t": ft.PASS}, attempt=2)]
    assert [
        s.test_id for s in ft.flaky_on_revision({"schema_version": 1, "window": 50, "runs": history_runs}, SHA_A)
    ] == ["t"]


def test_check_cli_blocks_flip_and_passes_stable_revision(tmp_path, capsys):
    path = write_history(
        tmp_path,
        run_with({"t": ft.FAIL}, revision=SHA_A, attempt=1),
        run_with({"t": ft.PASS}, revision=SHA_A, attempt=2),
        run_with({"t": ft.PASS}, revision=SHA_B, run_id="2"),
    )
    assert ft.main(["check", "--history", str(path), "--revision", SHA_A]) == 1
    assert "flaky check FAILED: 1 flaky" in capsys.readouterr().out
    # The flip on SHA_A does not leak into the next revision's check.
    assert ft.main(["check", "--history", str(path), "--revision", SHA_B]) == 0
    assert ft.main(["check", "--history", str(path), "--revision", SHA_A, "--max-flaky", "1"]) == 0


def test_check_cli_fails_closed_without_evidence(tmp_path):
    assert ft.main(["check", "--history", str(tmp_path / "none.json"), "--revision", SHA_A]) == 1
    path = write_history(tmp_path, run_with({"t": ft.PASS}, revision=SHA_B))
    assert ft.main(["check", "--history", str(path), "--revision", SHA_A]) == 1


# --------------------------------------------------------------------- gate --
def flaky_input(**kw):
    base = dict(
        total_tests=100,
        passed_tests=99,
        failed_tests=0,
        flaky_tests=1,
        flaky_test_ids=["flaky-1"],
        quarantined_test_ids=["flaky-1"],
    )
    base.update(kw)
    return QualityGateInput(**base)


def test_strict_policy_ignores_quarantine():
    result = evaluate_policy_gate(flaky_input(), PRESET_POLICIES["PRODUCTION_STRICT"])
    assert not result.passed
    assert any("1 flaky tests" in v and "flaky-1" in v for v in result.violations)
    assert result.signals["quarantined_flaky_test_ids"] == []


def test_staging_policy_excludes_quarantined_flakes():
    policy = PRESET_POLICIES["STAGING_STANDARD"]
    inp = flaky_input(passed_tests=97, flaky_tests=3, flaky_test_ids=["flaky-1", "flaky-2", "flaky-3"])
    result = evaluate_policy_gate(inp, policy)
    assert result.passed, result.violations  # 3 flaky - 1 quarantined = 2 <= threshold 2
    assert result.signals["quarantined_flaky_test_ids"] == ["flaky-1"]


def test_quarantine_never_hides_failures():
    result = evaluate_policy_gate(flaky_input(failed_tests=1, passed_tests=98), PRESET_POLICIES["PRODUCTION_STRICT"])
    assert result.signals["failed_tests"] == 1
    assert any("Failure rate" in v for v in result.violations)


def test_quarantine_errors_block_every_policy():
    for policy in PRESET_POLICIES.values():
        inp = QualityGateInput(total_tests=1, passed_tests=1, quarantine_errors=["entry 1: expired"])
        result = evaluate_policy_gate(inp, policy)
        assert not result.passed and "Quarantine registry: entry 1: expired" in result.violations


def test_cli_gate_blocks_on_expired_quarantine_and_names_flaky_tests(tmp_path):
    pw = tmp_path / "pw.json"
    pw.write_text(json.dumps(playwright_report({"pays by card": "flaky", "ok": "expected"})), encoding="utf-8")
    quarantine = tmp_path / "q.json"
    quarantine.write_text(json.dumps(registry(entry(added="2026-01-01", expires="2026-02-01"))), encoding="utf-8")
    md = tmp_path / "gate.md"
    code = run_cli(
        [
            "--policy",
            "STAGING_STANDARD",
            "--playwright-json",
            str(pw),
            "--quarantine",
            str(quarantine),
            "--output-markdown",
            str(md),
        ]
    )
    report = md.read_text(encoding="utf-8")
    assert code == 1
    assert "expired on 2026-02-01" in report
    assert PW_ID.format("pays by card") in report


def test_cli_gate_missing_quarantine_file_fails_closed(tmp_path):
    code = run_cli(["--total", "1", "--passed", "1", "--failed", "0", "--quarantine", str(tmp_path / "absent.json")])
    assert code == 1


def test_cli_gate_counts_pytest_flake_from_history(tmp_path):
    junit = tmp_path / "junit.xml"
    junit.write_text(
        """<testsuite tests="1" failures="0" errors="0" skipped="0">
      <testcase classname="tests.api.test_payments" name="test_pay"/></testsuite>""",
        encoding="utf-8",
    )
    test_id = "pytest::tests.api.test_payments::test_pay"
    history = write_history(tmp_path, run_with({test_id: ft.FAIL}, attempt=1), run_with({test_id: ft.PASS}, attempt=2))
    quarantine = tmp_path / "q.json"
    quarantine.write_text(json.dumps(registry(entry(test_id=test_id))), encoding="utf-8")
    common = ["--junit-xml", str(junit), "--flaky-history", str(history), "--revision", SHA_A]
    # STRICT: the re-run flip counts even though the report alone is green.
    assert run_cli(["--policy", "PRODUCTION_STRICT", *common]) == 1
    # DEV: the same flake is quarantined, so it does not count.
    assert run_cli(["--policy", "DEV_PR_FAST", "--quarantine", str(quarantine), *common]) == 0


def test_cli_gate_flaky_history_requires_revision(tmp_path):
    with pytest.raises(SystemExit):
        run_cli(["--total", "1", "--passed", "1", "--flaky-history", str(tmp_path / "h.json")])


def test_flake_rate_counts_every_failed_run_on_a_flipped_revision():
    runs = [run_with({"t": ft.FAIL if i % 2 else ft.PASS}, attempt=i + 1) for i in range(20)]
    history = ft.empty_history()
    for run in runs:
        history = ft.merge_run(history, run)
    [stats] = ft.flaky_tests(history)
    assert stats.flip_failures == 10 and stats.flake_rate == 0.5


def test_cli_gate_missing_flaky_history_fails_closed(tmp_path):
    assert (
        run_cli(
            [
                "--total",
                "1",
                "--passed",
                "1",
                "--failed",
                "0",
                "--flaky-history",
                str(tmp_path / "absent.json"),
                "--revision",
                SHA_A,
            ]
        )
        == 1
    )
