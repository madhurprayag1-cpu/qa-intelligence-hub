"""Offline checks for monitoring evidence and freshness."""
import importlib.util
import sys
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path

_SPEC = importlib.util.spec_from_file_location(
    "check_monitor_freshness", Path(__file__).resolve().parents[2] / "scripts/check_monitor_freshness.py"
)
monitor = importlib.util.module_from_spec(_SPEC)
sys.modules[_SPEC.name] = monitor
_SPEC.loader.exec_module(monitor)

NOW = datetime(2026, 12, 29, 12, tzinfo=UTC)
SHA = "a" * 40


def run(hours=0, conclusion="success", sha=SHA, status="completed"):
    return dict(id=42, created_at=(NOW - timedelta(hours=hours)).isoformat(),
                updated_at=(NOW - timedelta(hours=hours)).isoformat(),
                head_sha=sha, status=status, conclusion=conclusion)


def job(conclusion="success", measure="success"):
    return dict(name="Database size and slow queries", conclusion=conclusion,
                steps=[dict(name="Verify monitoring measurement", conclusion=measure)])


class TestMonitorFreshness(unittest.TestCase):
    def test_missing_or_stale_run_is_not_measured(self):
        for record in (None, run(hours=40)):
            self.assertEqual(monitor.assess(record, [], "Database size and slow queries", 36, NOW)[0],
                             "NOT_MEASURED")

    def test_recent_success_needs_actual_measurement_step(self):
        for jobs in ([], [job(measure="skipped")], [job(measure="failure")]):
            self.assertEqual(monitor.assess(run(), jobs, "Database size and slow queries", 36, NOW)[0],
                             "NOT_MEASURED")

    def test_recent_measured_success_passes(self):
        self.assertEqual(monitor.assess(run(), [job()], "Database size and slow queries", 36, NOW)[0],
                         "PASS")

    def test_failure_cannot_be_hidden_by_older_success(self):
        self.assertEqual(monitor.assess(run(conclusion="failure"), [job(conclusion="failure")],
                                       "Database size and slow queries", 36, NOW)[0], "FAIL")

    def test_pending_future_or_wrong_revision_is_not_measured(self):
        for record in (run(status="in_progress"), run(hours=-1), run(sha="b" * 40)):
            self.assertEqual(monitor.assess(record, [job()], "Database size and slow queries", 36,
                                           NOW, expected_sha=SHA)[0], "NOT_MEASURED")

    def test_smoke_rejects_empty_unknown_or_drifted_report(self):
        for report in ({}, {"verdict": "PASS", "served_revision": "unknown"},
                       {"verdict": "PASS", "served_revision": "b" * 40,
                        "summary": {"total": 12, "passed": 12, "failed": 0}}):
            self.assertEqual(monitor.report_status("smoke", report, SHA)[0], "NOT_MEASURED")

    def test_smoke_checks_served_revision_and_nonempty_results(self):
        report = {"verdict": "PASS", "served_revision": SHA,
                  "summary": {"total": 12, "passed": 12, "failed": 0}}
        self.assertEqual(monitor.report_status("smoke", report, SHA), ("PASS", SHA))
        report["summary"]["total"] = 0
        self.assertEqual(monitor.report_status("smoke", report, SHA)[0], "NOT_MEASURED")

    def test_live_eval_rejects_skip_incomplete_and_stale_revision(self):
        report = {"status": "passed", "evaluated_cases": 15, "total_cases": 15,
                  "metadata": {"revision": SHA}}
        self.assertEqual(monitor.report_status("llm", report, SHA), ("PASS", SHA))
        for edit in ({"status": "skipped"}, {"evaluated_cases": 14},
                     {"metadata": {"revision": "b" * 40}}):
            self.assertEqual(monitor.report_status("llm", report | edit, SHA)[0], "NOT_MEASURED")

    def test_measured_failed_smoke_is_fail(self):
        report = {"verdict": "FAIL", "served_revision": SHA,
                  "summary": {"total": 12, "passed": 11, "failed": 1}}
        self.assertEqual(monitor.report_status("smoke", report, SHA), ("FAIL", SHA))
