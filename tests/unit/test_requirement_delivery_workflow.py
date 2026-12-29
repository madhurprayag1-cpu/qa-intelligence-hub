"""Offline tests of the owner-dispatched read-only delivery workflow."""
import io
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = ROOT / ".github/workflows/requirement-delivery.yml"
REPO = "madhurprayag1-cpu/qa-intelligence-hub"
OWNER = "madhurprayag1-cpu"
SHA = "a" * 40
PATHS = ["frontend/src/example.tsx", "tests/unit/test_example.py"]


def step_script(name):
    """Extract a literal run block without PyYAML (not a CI dependency)."""
    lines = WORKFLOW.read_text(encoding="utf-8").splitlines()
    start = lines.index(f"      - name: {name}")
    offset = next(i for i in range(start, len(lines)) if lines[i] == "        run: |")
    body = []
    for line in lines[offset + 1:]:
        if line.strip() and not line.startswith(" " * 10):
            break
        body.append(line[10:])
    return "\n".join(body) + "\n"


def dispatch_env(**overrides):
    return {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "GITHUB_EVENT_NAME": "workflow_dispatch",
        "GITHUB_REPOSITORY": REPO,
        "GITHUB_REF": "refs/heads/main",
        "GITHUB_SHA": SHA,
        "GITHUB_ACTOR": OWNER,
        "TRIGGERING_ACTOR": OWNER,
        "APPROVED_BASE_SHA": SHA,
        **overrides,
    }


def issue(**overrides):
    return {
        "number": 12, "state": "open", "user": {"login": OWNER},
        "body": "### Problem statement\nSensitive untrusted body, never log it.\n",
        **overrides,
    }


def plan(**overrides):
    return {
        "mode": "dry-run", "state": {"stage": "PLANNED"},
        "mutation_performed": False, "release_authorized": False,
        "requirement_digest": "b" * 64, "base_sha": SHA,
        "approved_paths": PATHS, "acceptance_count": 3,
        "untrusted_extra": "SECRET_SENTINEL",
        **overrides,
    }


class TestRequirementDeliveryWorkflow(unittest.TestCase):
    def test_only_owner_dispatch_trigger_and_read_only_permissions(self):
        text = WORKFLOW.read_text(encoding="utf-8")
        self.assertIn("on:\n  workflow_dispatch:", text)
        for trigger in ("\n  issues:", "\n  issue_comment:", "\n  pull_request:", "\n  pull_request_target:"):
            self.assertNotIn(trigger, text.split("\npermissions:", 1)[0])
        self.assertIn("permissions:\n  contents: read\n  issues: read", text)
        self.assertNotIn(": write", text)
        self.assertNotIn("secrets.", text)
        self.assertIn("ref: ${{ github.sha }}", text)
        self.assertIn("persist-credentials: false", text)

    def test_preflight_accepts_exact_owner_main_dispatch(self):
        result = subprocess.run(["bash", "-c", step_script("Verify owner and immutable base")],
                                env=dispatch_env(), capture_output=True, text=True, check=False)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_preflight_refuses_other_actor_event_repo_ref_and_sha(self):
        for override in (
            {"GITHUB_ACTOR": "other"}, {"TRIGGERING_ACTOR": "other"},
            {"GITHUB_EVENT_NAME": "issues"}, {"GITHUB_REPOSITORY": "someone/fork"},
            {"GITHUB_REF": "refs/heads/feature"}, {"GITHUB_SHA": "main"},
            {"APPROVED_BASE_SHA": "b" * 40},
        ):
            with self.subTest(override=override):
                result = subprocess.run(["bash", "-c", step_script("Verify owner and immutable base")],
                                        env=dispatch_env(**override), capture_output=True,
                                        text=True, check=False)
                self.assertNotEqual(result.returncode, 0)

    def run_plan(self, *, issue_data=None, ref_sha=SHA, result_data=None, paths=PATHS,
                 issue_number="12", cli_code=0, expect_error=False):
        raw = step_script("Read trusted issue and run offline planner")
        start = raw.index("python3 - <<'PY'\n") + len("python3 - <<'PY'\n")
        code = raw[start:raw.rindex("\nPY")]
        responses = [
            io.BytesIO(json.dumps({"object": {"sha": ref_sha}}).encode()),
            io.BytesIO(json.dumps(issue_data if issue_data is not None else issue()).encode()),
        ]
        with tempfile.TemporaryDirectory() as temp:
            env = dispatch_env(
                GH_TOKEN="TOKEN_SENTINEL", ISSUE_NUMBER=issue_number,
                APPROVED_PATHS_JSON=json.dumps(paths), RUNNER_TEMP=temp,
            )
            with patch.dict(os.environ, env, clear=True), patch(
                "urllib.request.urlopen", side_effect=responses
            ) as urlopen, patch(
                "subprocess.run", return_value=subprocess.CompletedProcess(
                    [], cli_code, json.dumps(result_data if result_data is not None else plan()), "SECRET_STDERR"
                )
            ) as execute:
                if expect_error:
                    with self.assertRaises(SystemExit):
                        exec(compile(code, "workflow-planner", "exec"), {"__name__": "__main__"})
                else:
                    exec(compile(code, "workflow-planner", "exec"), {"__name__": "__main__"})
                report_path = Path(temp) / "requirement-delivery-plan.json"
                report = report_path.read_text() if report_path.exists() else None
                return urlopen.call_args_list, execute.call_args_list, report

    def test_fetches_verified_issue_and_runs_cli_without_token(self):
        reads, calls, output = self.run_plan()
        self.assertEqual([args.args[0].full_url for args in reads], [
            f"https://api.github.com/repos/{REPO}/git/ref/heads/main",
            f"https://api.github.com/repos/{REPO}/issues/12",
        ])
        self.assertEqual(len(calls), 1)
        command = calls[0].args[0]
        self.assertIn("delivery.orchestrator", command)
        self.assertIn(SHA, command)
        self.assertEqual(command.count("--approved-path"), 2)
        self.assertNotIn("GH_TOKEN", calls[0].kwargs["env"])
        self.assertNotIn("TOKEN_SENTINEL", str(calls[0].kwargs["env"]))
        report = json.loads(output)
        self.assertEqual(report["state"], "PLANNED")
        self.assertEqual(report["base_sha"], SHA)
        self.assertFalse(report["mutation_performed"])
        self.assertFalse(report["release_authorized"])
        self.assertNotIn("Sensitive untrusted", output)
        self.assertNotIn("SECRET_SENTINEL", output)

    def test_rejects_stale_main_and_untrusted_closed_or_pr_issue(self):
        for kwargs in (
            {"ref_sha": "c" * 40}, {"issue_data": issue(user={"login": "other"})},
            {"issue_data": issue(state="closed")}, {"issue_data": issue(pull_request={})},
            {"issue_data": issue(number=13)},
        ):
            with self.subTest(kwargs=kwargs):
                _, calls, output = self.run_plan(**kwargs, expect_error=True)
                self.assertEqual(calls, [])
                self.assertIsNone(output)

    def test_rejects_invalid_issue_number_duplicate_empty_and_unsafe_paths(self):
        for kwargs in (
            {"issue_number": "12?state=all"}, {"paths": []},
            {"paths": [PATHS[0], PATHS[0]]}, {"paths": ["../secret"]},
            {"paths": ["frontend/src/*"]}, {"paths": ["frontend/src/file\n.ts"]},
            {"paths": ["backend/app/example.py"]}, {"paths": ["tests/unit/test_payment.py"]},
        ):
            with self.subTest(kwargs=kwargs):
                reads, calls, output = self.run_plan(**kwargs, expect_error=True)
                self.assertEqual(reads, [])
                self.assertEqual(calls, [])
                self.assertIsNone(output)

    def test_rejects_failed_or_non_dry_run_planner_output(self):
        for kwargs in (
            {"cli_code": 2},
            {"result_data": plan(mutation_performed=True)},
            {"result_data": plan(release_authorized=True)},
            {"result_data": plan(state={"stage": "DEPLOYED"})},
            {"result_data": plan(base_sha="c" * 40)},
            {"result_data": plan(approved_paths=["frontend/src/other.ts"])},
            {"result_data": plan(acceptance_count=0)},
        ):
            with self.subTest(kwargs=kwargs):
                _, calls, output = self.run_plan(**kwargs, expect_error=True)
                self.assertEqual(len(calls), 1)
                self.assertIsNone(output)
