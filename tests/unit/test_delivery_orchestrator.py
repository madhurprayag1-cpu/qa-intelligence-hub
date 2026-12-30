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


class ReservedProviderSimulationTests(unittest.TestCase):
    def setUp(self):
        from datetime import datetime, timezone
        from delivery.state import ExecutionEnvelope
        from delivery.orchestrator import TrustedSpendRun
        from test_delivery_state import _envelope_payload

        self.now = datetime(2026, 12, 30, 0, 30, tzinfo=timezone.utc)
        data = _envelope_payload()
        owner = data["owner_login"]
        self.payload = {
            "repository": {"full_name": data["repository"]},
            "sender": {"login": owner},
            "issue": {
                "number": data["issue_number"],
                "state": "open",
                "user": {"login": owner},
                "body": "### Problem statement\nDemo\n### Proposed behavior\nDisplay demo\n### Testable acceptance criteria\n- first\n- second\n### Risks and dependencies\nNone.",
            },
        }
        requirement = parse_issue(
            self.payload,
            repository=data["repository"],
            trusted_owner=owner,
            base_sha=data["base_sha"],
            approved_paths=data["approved_paths"],
        )
        data["requirement_digest"] = requirement.digest
        self.envelope = ExecutionEnvelope.from_dict(data)
        self.run = TrustedSpendRun(
            data["repository"],
            owner,
            123,
            1,
            "workflow_dispatch",
            "refs/heads/main",
            ".github/workflows/requirement-delivery.yml",
            data["base_sha"],
            self.now,
        )
        self.args = dict(
            issue_payload=self.payload,
            envelope=self.envelope,
            approved_envelope_digest=self.envelope.digest,
            expected_test_source_sha=data["test_source_sha"],
            trusted_policy_digest=data["policy_digest"],
            trusted_authorization_id=data["authorization_id"],
            run=self.run,
            expected_run_id=123,
            clock=lambda: self.now,
            transport=self.transport,
            simulate_provider=self.provider,
        )
        self.claim = None
        self.calls = []
        self.provider_calls = 0
        self.fault = None
        self.expire_after_claim = False

    def transport(self, method, url, headers, body, timeout):
        from datetime import timedelta
        from delivery.github_app import CLAIM_PREFIX

        self.calls.append(method)
        self.assertTrue(url.startswith("https://api.github.com/repos/" + self.run.repository + "/git/"))
        self.assertEqual(headers["Authorization"], "Bearer synthetic-reservation-demo")
        expected_ref = CLAIM_PREFIX + self.envelope.digest
        data = self.envelope.to_dict()

        def reply(status, value):
            return status, json.dumps(value).encode()

        def ref(name, sha):
            return {"ref": name, "object": {"type": "commit", "sha": sha}}

        if url.endswith("/git/ref/heads/main"):
            return reply(200, ref("refs/heads/main", data["base_sha"]))
        if url.endswith("/git/ref/" + expected_ref.removeprefix("refs/")):
            if self.fault == "unknown_read":
                return reply(503, {})
            if self.claim is None:
                return reply(404, {})
            return reply(200, ref(expected_ref, "f" * 40 if self.fault == "wrong_readback" else self.claim))
        self.assertEqual(method, "POST")
        self.assertEqual(json.loads(body), {"ref": expected_ref, "sha": data["base_sha"]})
        self.claim = data["base_sha"]
        if self.expire_after_claim:
            self.now += timedelta(hours=2)
        if self.fault == "timeout":
            raise TimeoutError("synthetic uncertain claim")
        if self.fault == "collision":
            return reply(422, {})
        return reply(201, ref(expected_ref, "f" * 40 if self.fault == "wrong_receipt" else self.claim))

    def provider(self, requirement, *, budget):
        self.provider_calls += 1
        self.assertEqual(requirement.digest, self.envelope.to_dict()["requirement_digest"])
        self.assertEqual(budget, self.envelope.to_dict()["provider_budget"])
        self.assertEqual(self.claim, self.envelope.to_dict()["base_sha"])
        return {"input_tokens": 10, "output_tokens": 5, "estimated_cost_microusd": 20}

    def execute(self, **overrides):
        from delivery.orchestrator import simulate_reserved_provider_attempt

        return simulate_reserved_provider_attempt(**{**self.args, **overrides})

    def test_exact_claim_precedes_only_one_provider_simulation(self):
        result = self.execute()
        self.assertEqual(result["reservation"]["phase"], "COMPLETED")
        self.assertEqual(result["reservation"]["usage"], [10, 5, 20])
        self.assertTrue(result["provider_invoked"])
        self.assertFalse(result["live_authorized"])
        duplicate = self.execute()
        self.assertEqual(duplicate["status"], "CLAIM_UNCONFIRMED")
        self.assertFalse(duplicate["provider_invoked"])
        self.assertEqual(self.provider_calls, 1)
        self.assertEqual(self.calls.count("POST"), 1)

    def test_stale_rerun_wrong_actor_run_or_envelope_blocks_before_transport(self):
        from dataclasses import replace
        from datetime import timedelta

        for overrides in (
            {"run": replace(self.run, run_attempt=2)},
            {"expected_run_id": 456},
            {"trusted_policy_digest": "f" * 64},
            {"expected_test_source_sha": "e" * 40},
            {"transport": None},
            {"run": replace(self.run, actor="different")},
            {"run": replace(self.run, head_sha="e" * 40)},
            {"run": replace(self.run, started_at=self.now + timedelta(minutes=1))},
            {"clock": lambda: self.now + timedelta(hours=2)},
            {"approved_envelope_digest": "d" * 64},
            {
                "issue_payload": {
                    **self.payload,
                    "issue": {
                        **self.payload["issue"],
                        "body": self.payload["issue"]["body"].replace("Display demo", "Display other"),
                    },
                }
            },
        ):
            with self.subTest(overrides=overrides):
                with self.assertRaises(ValueError):
                    self.execute(**overrides)
        self.assertEqual(self.calls, [])
        self.assertEqual(self.provider_calls, 0)

    def test_unknown_or_conflicting_claim_never_invokes_provider(self):
        for fault in ("unknown_read", "timeout", "collision", "wrong_receipt", "wrong_readback"):
            with self.subTest(fault=fault):
                self.claim = None
                self.calls = []
                self.fault = fault
                result = self.execute()
                self.assertEqual(result["status"], "CLAIM_UNCONFIRMED")
                self.assertFalse(result["provider_invoked"])
                self.assertLessEqual(self.calls.count("POST"), 1)
        self.assertEqual(self.provider_calls, 0)

    def test_expiry_after_acknowledged_claim_abandons_without_provider(self):
        self.expire_after_claim = True
        result = self.execute()
        self.assertEqual(result["reservation"]["phase"], "ABANDONED")
        self.assertFalse(result["provider_invoked"])
        self.assertEqual(self.provider_calls, 0)

    def test_unknown_provider_usage_is_terminal_and_never_replayed(self):
        def uncertain(*args, **kwargs):
            self.provider_calls += 1
            raise TimeoutError("synthetic provider timeout")

        result = self.execute(simulate_provider=uncertain)
        self.assertEqual(result["reservation"]["phase"], "UNKNOWN_SPEND")
        self.assertTrue(result["provider_invoked"])
        self.assertFalse(result["reservation"]["replay_authorized"])
        self.assertEqual(self.execute()["status"], "CLAIM_UNCONFIRMED")
        self.assertEqual(self.provider_calls, 1)

    def test_malformed_usage_cannot_complete_claim_or_be_replayed(self):
        def invalid(*args, **kwargs):
            self.provider_calls += 1
            return {"input_tokens": 99999, "output_tokens": 2, "estimated_cost_microusd": 0}

        result = self.execute(simulate_provider=invalid)
        self.assertEqual(result["reservation"]["phase"], "UNKNOWN_SPEND")
        self.assertIsNone(result["reservation"]["usage"])
        self.assertEqual(self.execute()["status"], "CLAIM_UNCONFIRMED")
        self.assertEqual(self.provider_calls, 1)
