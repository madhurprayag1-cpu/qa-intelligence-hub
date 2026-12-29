import json
import unittest
from delivery.orchestrator import dry_run
from delivery.intake import parse_issue


class OrchestratorTests(unittest.TestCase):
    def test_dry_run_has_no_mutation_or_release_action(self):
        repo, sha, paths = "owner/repo", "a" * 40, ("frontend/src/demo.tsx", "tests/ui/demo.spec.ts")
        payload = {
            "repository": {"full_name": repo},
            "sender": {"login": "owner"},
            "issue": {
                "number": 17,
                "state": "open",
                "user": {"login": "owner"},
                "body": "### Problem statement\nNeed a demo.\n### Proposed behavior\nShow demo.\n### Testable acceptance criteria\n- Shows demo\n### Risks and dependencies\nNone.",
            },
        }
        req = parse_issue(payload, repository=repo, trusted_owner="owner", base_sha=sha, approved_paths=paths)
        result = dry_run(req)
        self.assertEqual(result["mode"], "dry-run")
        self.assertEqual(result["base_sha"], sha)
        self.assertEqual(result["approved_paths"], list(paths))
        self.assertEqual(result["state"]["stage"], "PLANNED")
        self.assertFalse(result["release_authorized"])
        self.assertFalse(result["mutation_performed"])
        self.assertEqual(json.dumps(result, sort_keys=True), json.dumps(dry_run(req), sort_keys=True))

    def test_end_to_end_fake_provider_and_actual_subprocess(self):
        import hashlib
        import subprocess
        import sys
        import tempfile
        from pathlib import Path
        from dataclasses import replace
        from delivery.orchestrator import execute_candidate, ExecutionBudget
        from delivery.runner import FileChange, PatchProposal, CandidateResult, SandboxTestResult

        repo, sha = "owner/repo", "a" * 40
        paths = ("tests/unit/demo_fixture.py", "tests/unit/test_demo.py")
        payload = {
            "repository": {"full_name": repo},
            "sender": {"login": "owner"},
            "issue": {
                "number": 17,
                "state": "open",
                "user": {"login": "owner"},
                "body": "### Problem statement\nNeed a demo.\n### Proposed behavior\nShow demo.\n### Testable acceptance criteria\n- Shows demo\n### Risks and dependencies\nNone.",
            },
        }
        req = parse_issue(payload, repository=repo, trusted_owner="owner", base_sha=sha, approved_paths=paths)

        def provider(requirement, *, budget):
            self.assertEqual(requirement, req)
            return PatchProposal(
                (
                    FileChange(paths[0], "def demo(): return 'hello'"),
                    FileChange(paths[1], "import runpy; assert runpy.run_path('demo_fixture.py')['demo']() == 'hello'"),
                )
            )

        def sandbox(requirement, proposal, *, budget):
            # Known fixture only: this subprocess does real execution with the
            # deterministic fake provider's test, not an arbitrary model patch.
            self.assertIn("demo_fixture.py", proposal.files[1].content)
            with tempfile.TemporaryDirectory() as tmp:
                for file in proposal.files:
                    (Path(tmp) / Path(file.path).name).write_text(file.content, encoding="utf-8")
                proc = subprocess.run(
                    (sys.executable, "-I", "-c", "import runpy; runpy.run_path('test_demo.py')"),
                    cwd=tmp,
                    capture_output=True,
                    timeout=budget.timeout_seconds,
                    env={},
                    check=False,
                )
            xml = (
                b'<testsuite><testcase name="demo"/></testsuite>'
                if proc.returncode == 0
                else b'<testsuite><testcase name="demo"><failure/></testcase></testsuite>'
            )
            revision = hashlib.sha1(proposal.files[0].content.encode()).hexdigest()
            return CandidateResult(revision, paths, SandboxTestResult(revision, "fake-run", xml, proc.returncode))

        result = execute_candidate(
            req,
            provider=provider,
            sandbox=sandbox,
            coding_agent="coder",
            reviewing_agent="verifier",
            budget=ExecutionBudget(timeout_seconds=10),
        )
        self.assertEqual(result["mode"], "candidate")
        self.assertEqual(result["state"]["stage"], "REVIEWED")
        self.assertTrue(result["focused_review_passed"])
        self.assertFalse(result["independent_review_verified"])
        self.assertFalse(result["publication_authorized"])
        self.assertTrue(result["draft_request"]["requires_independent_verification"])
        self.assertFalse(result["release_authorized"])
        self.assertFalse(result["draft_created"])
        self.assertEqual(result["draft_request"]["draft"], True)
        blocked = execute_candidate(
            req,
            provider=provider,
            sandbox=sandbox,
            coding_agent="same",
            reviewing_agent="same",
            budget=ExecutionBudget(timeout_seconds=10),
        )
        self.assertEqual(blocked["state"]["stage"], "BLOCKED")
        self.assertNotIn("draft_request", blocked)

        def wrong_provider(requirement, *, budget):
            proposal = provider(requirement, budget=budget)
            return PatchProposal((FileChange(paths[0], "def demo(): return 'wrong'"), proposal.files[1]))

        failed = execute_candidate(
            req,
            provider=wrong_provider,
            sandbox=sandbox,
            coding_agent="coder",
            reviewing_agent="verifier",
            budget=ExecutionBudget(timeout_seconds=10),
        )
        self.assertEqual(failed["state"]["stage"], "BLOCKED")
        self.assertNotIn("draft_request", failed)
        risky = replace(req, risks="Production database migration")

        def must_not_run(*args, **kwargs):
            self.fail("Risky requirement reached provider")

        self.assertEqual(
            execute_candidate(
                risky,
                provider=must_not_run,
                sandbox=sandbox,
                coding_agent="coder",
                reviewing_agent="verifier",
                budget=ExecutionBudget(timeout_seconds=10),
            )["state"]["stage"],
            "BLOCKED",
        )
