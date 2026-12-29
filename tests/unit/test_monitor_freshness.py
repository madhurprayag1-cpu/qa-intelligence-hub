"""Offline checks for monitoring evidence, fail-closed verdicts and provenance."""

import importlib.util
import os
import re
import subprocess
import textwrap
import tempfile
import sys
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
_SPEC = importlib.util.spec_from_file_location("check_monitor_freshness", ROOT / "scripts/check_monitor_freshness.py")
monitor = importlib.util.module_from_spec(_SPEC)
sys.modules[_SPEC.name] = monitor
_SPEC.loader.exec_module(monitor)

NOW = datetime(2026, 12, 29, 12, tzinfo=UTC)
SHA = "a" * 40
PREVIOUS = "b" * 40
DB = "Database size and slow queries"
LLM = "Live LLM RAG evaluation (budgeted)"


def run(hours=0, conclusion="success", sha=SHA, status="completed", event="schedule", branch="main"):
    return dict(
        id=42,
        created_at=(NOW - timedelta(hours=hours)).isoformat(),
        updated_at=(NOW - timedelta(hours=hours)).isoformat(),
        head_sha=sha,
        status=status,
        conclusion=conclusion,
        event=event,
        head_branch=branch,
    )


def job(conclusion="success", measure="success", failed="skipped", enforce="success", name=DB):
    return dict(
        name=name,
        status="completed",
        conclusion=conclusion,
        steps=[
            dict(name="Verify monitoring measurement", conclusion=measure),
            dict(name="Record measured failure", conclusion=failed),
            dict(name="Enforce monitoring observation", conclusion=enforce),
        ],
    )


def smoke(revision=SHA, *, fail=False, warnings=False):
    checks = [
        {"name": "api-health", "passed": not fail, "blocking": True},
        {"name": "readiness", "passed": True, "blocking": True},
    ]
    if warnings:
        checks.append({"name": "older-build-feature", "passed": False, "blocking": False})
    return {
        "verdict": "FAIL" if fail else "PASS",
        "served_revision": revision,
        "summary": {
            "total": len(checks),
            "passed": sum(c["passed"] for c in checks),
            "failed": int(fail),
            "warnings": int(warnings),
        },
        "checks": checks,
        "run_id": "42",
        "generated_at": NOW.isoformat(),
    }


def llm(revision=SHA):
    return {
        "status": "passed",
        "evaluated_cases": 2,
        "total_cases": 2,
        "passed_cases": 1,
        "not_run_cases": [],
        "cases": [{"id": "a", "passed": True}, {"id": "b", "passed": False}],
        "metadata": {"revision": revision, "run_id": "42", "evaluated_at": NOW.isoformat()},
    }


class TestMonitorFreshness(unittest.TestCase):
    def test_missing_or_stale_run_is_not_measured(self):
        for record in (None, run(hours=40)):
            self.assertEqual(monitor.assess(record, [], DB, 36, NOW)[0], "NOT_MEASURED")

    def test_recent_success_needs_pass_and_enforcement_markers(self):
        for jobs in (
            [],
            [job(measure="skipped")],
            [job(measure="failure")],
            [job(enforce="skipped")],
            [job(failed="success")],
            [
                dict(
                    name=DB,
                    conclusion="success",
                    steps=[dict(name="Verify monitoring measurement", conclusion="success")],
                )
            ],
        ):
            self.assertEqual(monitor.assess(run(), jobs, DB, 36, NOW)[0], "NOT_MEASURED")

    def test_recent_measured_success_passes(self):
        self.assertEqual(monitor.assess(run(), [job()], DB, 36, NOW)[0], "PASS")

    def test_measured_failure_has_distinct_marker_and_failed_enforcement(self):
        measured_fail = job(conclusion="failure", measure="skipped", failed="success", enforce="failure")
        self.assertEqual(monitor.assess(run(conclusion="failure"), [measured_fail], DB, 36, NOW)[0], "FAIL")
        # A green job with a measured FAIL marker must never become PASS.
        self.assertEqual(
            monitor.assess(run(), [job(measure="skipped", failed="success")], DB, 36, NOW)[0], "NOT_MEASURED"
        )

    def test_required_not_measured_is_not_pass_even_if_job_green(self):
        self.assertEqual(monitor.assess(run(), [job(measure="skipped")], DB, 36, NOW)[0], "NOT_MEASURED")

    def test_pending_future_or_wrong_revision_or_event_is_not_measured(self):
        for record in (
            run(status="in_progress"),
            run(hours=-1),
            run(sha=PREVIOUS),
            run(event="pull_request"),
            run(branch="feature"),
        ):
            self.assertEqual(monitor.assess(record, [job()], DB, 36, NOW, expected_sha=SHA)[0], "NOT_MEASURED")

    def test_opted_out_llm_is_distinct_not_required_green(self):
        disabled = {"name": "Live evaluation disabled by owner opt-out", "status": "completed", "conclusion": "success"}
        skipped = {"name": LLM, "status": "completed", "conclusion": "skipped"}
        self.assertEqual(monitor.assess(run(), [disabled, skipped], LLM, 40, NOW)[0], "DISABLED")
        self.assertEqual(monitor.assess(run(), [skipped], LLM, 40, NOW)[0], "NOT_MEASURED")
        self.assertEqual(monitor.assess(run(), [disabled, job(name=LLM)], LLM, 40, NOW)[0], "NOT_MEASURED")
        self.assertEqual(monitor.assess(run(), [disabled, skipped], DB, 36, NOW)[0], "NOT_MEASURED")

    def test_smoke_rejects_empty_unknown_drifted_or_contradictory_report(self):
        malformed = smoke()
        malformed["summary"]["passed"] = 1
        for report in ({}, smoke("unknown"), smoke(PREVIOUS), malformed):
            self.assertEqual(monitor.report_status("smoke", report, SHA)[0], "NOT_MEASURED")

    def test_smoke_checks_served_revision_and_all_accounted_results(self):
        self.assertEqual(monitor.report_status("smoke", smoke(), SHA), ("PASS", SHA))
        # An explicitly nonblocking warning is accounted, not a hidden skip.
        self.assertEqual(monitor.report_status("smoke", smoke(warnings=True), SHA), ("PASS", SHA))
        report = smoke()
        report["checks"] = []
        self.assertEqual(monitor.report_status("smoke", report, SHA)[0], "NOT_MEASURED")

    def test_smoke_measured_failure(self):
        self.assertEqual(monitor.report_status("smoke", smoke(fail=True), SHA), ("FAIL", SHA))

    def test_routine_smoke_records_actual_stable_previous_revision(self):
        measured = monitor.observation(
            "smoke", smoke(PREVIOUS), step_outcome="success", before=PREVIOUS, after=PREVIOUS
        )
        self.assertEqual(measured, ("PASS", PREVIOUS, PREVIOUS))

    def test_routine_smoke_blocks_revision_switch_or_unknown(self):
        for before, after in ((SHA, PREVIOUS), ("unknown", SHA), (SHA, "unknown")):
            self.assertEqual(
                monitor.observation("smoke", smoke(), step_outcome="success", before=before, after=after)[0],
                "NOT_MEASURED",
            )

    def test_explicit_release_smoke_blocks_wrong_revision(self):
        self.assertEqual(
            monitor.observation(
                "smoke", smoke(PREVIOUS), step_outcome="success", expected_sha=SHA, before=PREVIOUS, after=PREVIOUS
            ),
            ("FAIL", PREVIOUS, SHA),
        )
        self.assertEqual(
            monitor.observation("smoke", smoke(), step_outcome="success", expected_sha=SHA, before=PREVIOUS, after=SHA),
            ("PASS", SHA, SHA),
        )

    def test_failed_report_cannot_be_green_when_command_exits_zero(self):
        self.assertEqual(
            monitor.observation("smoke", smoke(fail=True), step_outcome="success", before=SHA, after=SHA)[0],
            "FAIL",
        )
        self.assertEqual(
            monitor.observation("smoke", smoke(), step_outcome="failure", before=SHA, after=SHA)[0],
            "NOT_MEASURED",
        )

    def test_live_eval_rejects_skip_incomplete_and_stale_revision(self):
        report = llm()
        self.assertEqual(monitor.report_status("llm", report, SHA), ("PASS", SHA))
        for edit in (
            {"status": "skipped"},
            {"evaluated_cases": 1},
            {"metadata": {"revision": PREVIOUS}},
            {"cases": []},
            {"passed_cases": 2},
        ):
            self.assertEqual(monitor.report_status("llm", report | edit, SHA)[0], "NOT_MEASURED")

    def test_live_eval_status_failure_even_if_command_green(self):
        self.assertEqual(
            monitor.observation("llm", llm() | {"status": "failed"}, step_outcome="success", expected_sha=SHA)[0],
            "FAIL",
        )
        self.assertEqual(monitor.observation("llm", llm(), step_outcome="skipped", expected_sha=SHA)[0], "NOT_MEASURED")

    def test_report_provenance_requires_run_and_fresh_timestamp(self):
        self.assertTrue(monitor.report_current("smoke", smoke(), "42", NOW))
        self.assertFalse(monitor.report_current("smoke", smoke() | {"run_id": "41"}, "42", NOW))
        self.assertFalse(
            monitor.report_current(
                "smoke", smoke() | {"generated_at": (NOW - timedelta(hours=2)).isoformat()}, "42", NOW
            )
        )
        self.assertTrue(monitor.report_current("llm", llm(), "42", NOW))

    def test_workflows_enforce_real_observations_and_trusted_main(self):
        for workflow in ("db-health.yml", "uptime-probe.yml", "nightly-llm-eval.yml", "post-deploy-smoke.yml"):
            data = (ROOT / ".github/workflows" / workflow).read_text()
            with self.subTest(workflow=workflow):
                self.assertIn("name: Record measured failure", data)
                self.assertIn("name: Enforce monitoring observation", data)
                self.assertIn("github.ref == 'refs/heads/main'", data)
        db = (ROOT / ".github/workflows/db-health.yml").read_text()
        self.assertLess(db.index("github.ref == 'refs/heads/main'"), db.index("environment: db-health"))
        smoke_workflow = (ROOT / ".github/workflows/post-deploy-smoke.yml").read_text()
        self.assertIn("github.event.deployment.sha == github.sha", smoke_workflow)
        self.assertIn("ref: ${{ github.sha }}", smoke_workflow)
        self.assertIn("post-deploy-smoke-release", smoke_workflow)
        self.assertIn('git merge-base --is-ancestor "$expected" "$GITHUB_SHA"', smoke_workflow)
        self.assertIn('git rev-parse --verify "${expected}^{commit}"', smoke_workflow)
        alert = (ROOT / ".github/workflows/slack-alert.yml").read_text()
        self.assertIn("github.ref == 'refs/heads/main'", alert)
        self.assertIn("not_measured", alert)
        self.assertIn("ref: ${{ github.sha }}", alert)

    def test_required_observation_shell_gate_exits_nonzero_on_fail_or_unmeasured(self):
        for workflow in ("db-health.yml", "uptime-probe.yml", "nightly-llm-eval.yml", "post-deploy-smoke.yml"):
            content = (ROOT / ".github/workflows" / workflow).read_text()
            match = re.search(r'          case "\$OBSERVATION" in\n.*?\n          esac', content, flags=re.DOTALL)
            self.assertIsNotNone(match)
            for verdict, expected in (("PASS", 0), ("FAIL", 1), ("NOT_MEASURED", 2), ("", 2)):
                with self.subTest(workflow=workflow, verdict=verdict):
                    process = subprocess.run(
                        ["bash", "-c", textwrap.dedent(match.group())],
                        env={"PATH": os.defpath, "OBSERVATION": verdict},
                        capture_output=True,
                        check=False,
                        timeout=5,
                    )
                    self.assertEqual(process.returncode, expected)

    def test_explicit_target_verification_resolves_unique_prefix_and_rejects_nonmain_commit(self):
        content = (ROOT / ".github/workflows/post-deploy-smoke.yml").read_text().splitlines()
        start = content.index("      - name: Verify exact target SHA and main ancestry")
        script_start = next(i for i in range(start, len(content)) if content[i] == "        run: |")
        body = []
        for line in content[script_start + 1 :]:
            if line.strip() and not line.startswith(" " * 10):
                break
            body.append(line[10:])
        script = "\n".join(body)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            git_env = {
                "PATH": os.environ.get("PATH", os.defpath),
                "GIT_CONFIG_NOSYSTEM": "1",
                "GIT_CONFIG_GLOBAL": "/dev/null",
                "GIT_AUTHOR_NAME": "Fixture",
                "GIT_AUTHOR_EMAIL": "fixture@example.invalid",
                "GIT_COMMITTER_NAME": "Fixture",
                "GIT_COMMITTER_EMAIL": "fixture@example.invalid",
            }

            def git(*args):
                return (
                    subprocess.check_output(["git", *args], cwd=root, env=git_env, stderr=subprocess.DEVNULL)
                    .decode()
                    .strip()
                )

            git("init", "-q", "--initial-branch=main", "--template=")
            git("commit", "-qm", "main fixture", "--allow-empty")
            main_sha = git("rev-parse", "HEAD")
            git("checkout", "-qb", "other")
            git("commit", "-qm", "other fixture", "--allow-empty")
            other_sha = git("rev-parse", "HEAD")
            git("checkout", "-q", "main")
            output = root / "github-output"
            env = git_env | {
                "GITHUB_OUTPUT": str(output),
                "EVENT_NAME": "workflow_dispatch",
                "TARGET_URL": "https://fixture.invalid",
                "PRODUCTION_URL": "https://fixture.invalid",
                "PROFILE": "production",
                "GITHUB_SHA": main_sha,
            }
            passed = subprocess.run(
                ["bash", "-c", script],
                env=env | {"EXPECTED_INPUT": main_sha[:8]},
                cwd=root,
                capture_output=True,
                check=False,
                timeout=10,
            )
            self.assertEqual(passed.returncode, 0, passed.stderr)
            self.assertEqual(output.read_text().strip(), f"expected_revision={main_sha}")
            rejected = subprocess.run(
                ["bash", "-c", script],
                env=env | {"EXPECTED_INPUT": other_sha},
                cwd=root,
                capture_output=True,
                check=False,
                timeout=10,
            )
            self.assertNotEqual(rejected.returncode, 0)
            self.assertIn(b"not reachable from the trusted main checkout", rejected.stdout)
