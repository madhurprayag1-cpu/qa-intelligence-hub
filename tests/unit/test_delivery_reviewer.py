import unittest
from delivery.reviewer import review
from delivery.runner import evaluate_junit

SHA = "a" * 40
REQ = "b" * 64
PATH = "tests/unit/test_demo.py"


def evidence(revision=SHA, exit_code=0):
    return evaluate_junit(
        b'<testsuite><testcase name="x"/></testsuite>', revision=revision, run_id="r1", exit_code=exit_code
    )


class ReviewerTests(unittest.TestCase):
    def test_review_requires_exact_candidate_and_independent_reviewer(self):
        params = dict(
            expected_revision=SHA,
            requirement_digest=REQ,
            changed_paths=[PATH],
            approved_paths=[PATH],
            coding_agent="coder",
            reviewing_agent="reviewer",
        )
        self.assertTrue(review(evidence=evidence(), **params).passed)
        self.assertFalse(review(evidence=evidence("c" * 40), **params).passed)
        self.assertFalse(review(evidence=evidence(exit_code=1), **params).passed)
        self.assertFalse(review(evidence=None, **params).passed)
        self.assertFalse(review(evidence=evidence(), **{**params, "reviewing_agent": "coder"}).passed)
        self.assertFalse(review(evidence=evidence(), **{**params, "changed_paths": ["AGENTS.md"]}).passed)


class IndependentPublishEvidenceTests(unittest.TestCase):
    def _inputs(self):
        from hashlib import sha256
        from delivery.intake import Requirement
        from delivery.reviewer import IndependentReviewEvidence

        base, revision = "c" * 40, SHA
        req = Requirement(
            "owner/repo", 17, base, (PATH,), "Problem", "Behavior", ("Criterion A", "Criterion B"), "None", REQ
        )
        junit = b'<testsuite tests="2"><testcase classname="trusted.unit" name="case_a"/><testcase classname="trusted.unit" name="case_b"/></testsuite>'
        record = IndependentReviewEvidence(
            source_id="protected-workflow",
            verifier_id="verified-reviewer",
            run_id="trusted-run-1",
            requirement_digest=REQ,
            base_sha=base,
            revision=revision,
            test_source_sha=base,
            junit=junit,
            report_digest=sha256(junit).hexdigest(),
            exit_code=0,
        )
        params = dict(
            requirement=req,
            expected_requirement_digest=REQ,
            expected_base_sha=base,
            expected_revision=revision,
            changed_paths=(PATH,),
            coding_agent="coder",
            trusted_verifier_id="verified-reviewer",
            trusted_source_id="protected-workflow",
            trusted_run_id="trusted-run-1",
            trusted_test_source_sha=base,
            expected_coverage={0: (("trusted.unit", "case_a"),), 1: (("trusted.unit", "case_b"),)},
        )
        return record, params

    def test_expected_independent_cases_verify_but_never_authorize_publication(self):
        from delivery.reviewer import review_publish_evidence

        record, params = self._inputs()
        result = review_publish_evidence(record=record, **params)
        self.assertTrue(result.passed)
        self.assertFalse(result.publication_authorized)
        self.assertFalse(result.release_authorized)

    def test_irrelevant_or_incomplete_tests_cannot_substitute_expected_coverage(self):
        from dataclasses import replace
        from hashlib import sha256
        from delivery.reviewer import review_publish_evidence

        record, params = self._inputs()
        for xml in (
            b'<testsuite><testcase classname="trusted.unit" name="irrelevant"/></testsuite>',
            b'<testsuite><testcase classname="trusted.unit" name="case_a"/></testsuite>',
            b'<testsuite><testcase classname="trusted.unit" name="case_a"/><testcase classname="trusted.unit" name="wrong"/></testsuite>',
        ):
            replaced = replace(record, junit=xml, report_digest=sha256(xml).hexdigest())
            with self.subTest(xml=xml):
                self.assertFalse(review_publish_evidence(record=replaced, **params).passed)
        self.assertFalse(
            review_publish_evidence(
                record=record, **(params | {"expected_coverage": {0: (("trusted.unit", "case_a"),)}})
            ).passed
        )

    def test_missing_wrong_revision_digest_source_or_candidate_owned_test_snapshot_blocks(self):
        from dataclasses import replace
        from delivery.reviewer import review_publish_evidence

        record, params = self._inputs()
        self.assertFalse(review_publish_evidence(record=None, **params).passed)
        self.assertFalse(
            review_publish_evidence(record=record, **(params | {"expected_requirement_digest": "f" * 64})).passed
        )
        self.assertFalse(review_publish_evidence(record=record, **(params | {"expected_base_sha": "f" * 40})).passed)
        for field, value in (
            ("source_id", "untrusted"),
            ("verifier_id", "coder"),
            ("run_id", "wrong-run"),
            ("requirement_digest", "f" * 64),
            ("report_digest", "f" * 64),
            ("base_sha", "e" * 40),
            ("revision", "e" * 40),
            ("test_source_sha", SHA),
            ("exit_code", 1),
        ):
            with self.subTest(field=field):
                self.assertFalse(review_publish_evidence(record=replace(record, **{field: value}), **params).passed)
        self.assertFalse(
            review_publish_evidence(
                record=replace(record, test_source_sha=SHA), **(params | {"trusted_test_source_sha": SHA})
            ).passed
        )
        self.assertFalse(
            review_publish_evidence(
                record=replace(record, verifier_id="coder"), **(params | {"trusted_verifier_id": "coder"})
            ).passed
        )


class AuthenticatedAcceptanceTests(unittest.TestCase):
    def _inputs(self):
        import io
        import json
        import zipfile
        from datetime import UTC, datetime
        from hashlib import sha256

        from delivery.intake import Requirement
        from delivery.state import ExecutionEnvelope
        from delivery.reviewer import TrustedAcceptanceRun, acceptance_coverage_digest

        repo = "madhurprayag1-cpu/qa-intelligence-hub"
        req = Requirement(repo, 17, "c" * 40, (PATH,), "Problem", "Behavior", ("Criterion",), "None", REQ)
        envelope = ExecutionEnvelope.from_dict(
            {
                "schema_version": 1,
                "repository": repo,
                "owner_login": "madhurprayag1-cpu",
                "issue_number": 17,
                "requirement_digest": REQ,
                "base_sha": req.base_sha,
                "test_source_sha": req.base_sha,
                "acceptance_count": 1,
                "expected_coverage": [{"criterion_index": 0, "case_ids": [["trusted.unit", "case_a"]]}],
                "approved_paths": [PATH],
                "sandbox_image": "ghcr.io/" + repo + "-autosdlc-sandbox@sha256:" + "d" * 64,
                "provider_budget": {
                    "provider_name": "openai",
                    "model": "approved-model-v1",
                    "max_input_bytes": 32000,
                    "max_input_tokens": 1000,
                    "max_output_tokens": 100,
                    "max_total_tokens": 1100,
                    "max_patch_bytes": 16000,
                    "timeout_seconds": 60,
                    "max_cost_microusd": 10000,
                    "input_rate_microusd_per_million": 1000000,
                    "output_rate_microusd_per_million": 2000000,
                },
                "policy_digest": "e" * 64,
                "authorization_id": "owner-approval-1",
                "attempt": 1,
                "issued_at": "2026-12-30T00:00:00Z",
                "expires_at": "2026-12-30T01:00:00Z",
            }
        )
        report = b'<testsuite tests="1"><testcase classname="trusted.unit" name="case_a"/></testsuite>'
        receipt = {
            "envelope_digest": envelope.digest,
            "requirement_digest": req.digest,
            "base_sha": req.base_sha,
            "revision": SHA,
            "tree_sha": "d" * 40,
            "parent_sha": req.base_sha,
            "test_source_sha": req.base_sha,
            "coverage_digest": acceptance_coverage_digest(envelope),
            "run_id": 10,
            "run_attempt": 1,
            "job_id": 20,
            "report_digest": sha256(report).hexdigest(),
            "exit_code": 0,
        }

        def archive(*, receipt=receipt, report=report, extra=False):
            data = io.BytesIO()
            with zipfile.ZipFile(data, "w") as output:
                output.writestr("receipt.json", json.dumps(receipt))
                output.writestr("junit.xml", report)
                if extra:
                    output.writestr("../other", b"no")
            return data.getvalue()

        payload = archive()
        trusted = TrustedAcceptanceRun(
            repository=repo,
            workflow_path=".github/workflows/requirement-delivery.yml",
            workflow_sha=req.base_sha,
            actor="madhurprayag1-cpu",
            run_id=10,
            run_attempt=1,
            job_id=20,
            artifact_id=30,
            artifact_sha256=sha256(payload).hexdigest(),
            started_at=datetime(2026, 12, 30, 0, 10, tzinfo=UTC),
            completed_at=datetime(2026, 12, 30, 0, 20, tzinfo=UTC),
            conclusion="success",
        )
        params = dict(
            requirement=req,
            envelope=envelope,
            approved_envelope_digest=envelope.digest,
            expected_revision=SHA,
            expected_tree_sha="d" * 40,
            changed_paths=(PATH,),
            coding_agent="coder",
            trusted_run=trusted,
            artifact_zip=payload,
            expected_run_id=10,
            expected_run_attempt=1,
            expected_job_id=20,
            expected_artifact_id=30,
            trusted_workflow_path=trusted.workflow_path,
            trusted_workflow_sha=trusted.workflow_sha,
            now=datetime(2026, 12, 30, 0, 30, tzinfo=UTC),
        )
        return params, receipt, report, archive

    def test_authenticated_native_archive_matches_owner_envelope_and_candidate(self):
        from delivery.reviewer import review_authenticated_acceptance

        params, _, _, _ = self._inputs()
        result = review_authenticated_acceptance(**params)
        self.assertTrue(result.passed)
        self.assertFalse(result.publication_authorized)
        self.assertFalse(result.release_authorized)

    def test_forged_receipt_wrong_report_or_unsafe_archive_rejected(self):
        from dataclasses import replace
        from hashlib import sha256
        from delivery.reviewer import review_authenticated_acceptance

        params, receipt, report, archive = self._inputs()
        for key, wrong in (
            ("tree_sha", "e" * 40),
            ("parent_sha", "e" * 40),
            ("coverage_digest", "f" * 64),
            ("envelope_digest", "f" * 64),
            ("run_attempt", 2),
            ("revision", "e" * 40),
            ("test_source_sha", SHA),
            ("exit_code", True),
            ("report_digest", "f" * 64),
        ):
            with self.subTest(key=key):
                blob = archive(receipt=receipt | {key: wrong})
                # Even a correctly hashed artifact cannot change approved context.
                trusted = replace(params["trusted_run"], artifact_sha256=sha256(blob).hexdigest())
                self.assertFalse(
                    review_authenticated_acceptance(**(params | {"artifact_zip": blob, "trusted_run": trusted})).passed
                )
        for blob in (archive(report=report.replace(b"case_a", b"other")), archive(extra=True), b"not a zip"):
            trusted = replace(params["trusted_run"], artifact_sha256=sha256(blob).hexdigest())
            self.assertFalse(
                review_authenticated_acceptance(**(params | {"artifact_zip": blob, "trusted_run": trusted})).passed
            )
        self.assertFalse(review_authenticated_acceptance(**(params | {"artifact_zip": archive(extra=True)})).passed)

    def test_stale_replayed_or_untrusted_native_observation_rejected(self):
        from dataclasses import replace
        from datetime import UTC, datetime
        from delivery.reviewer import review_authenticated_acceptance

        params, _, _, _ = self._inputs()
        for key, wrong in (
            ("run_id", 11),
            ("run_attempt", 2),
            ("job_id", 21),
            ("artifact_id", 31),
            ("repository", "other/repo"),
            ("actor", "other-user"),
            ("conclusion", "failure"),
            ("workflow_sha", "e" * 40),
            ("workflow_path", ".github/workflows/other.yml"),
            ("started_at", datetime(2026, 12, 29, 23, 59, tzinfo=UTC)),
            ("completed_at", datetime(2026, 12, 30, 0, 31, tzinfo=UTC)),
        ):
            with self.subTest(key=key):
                self.assertFalse(
                    review_authenticated_acceptance(
                        **(params | {"trusted_run": replace(params["trusted_run"], **{key: wrong})})
                    ).passed
                )
        for changed in (
            {"trusted_run": None},
            {"expected_run_attempt": 2},
            {"approved_envelope_digest": "f" * 64},
            {"now": datetime(2026, 12, 30, 1, 0, tzinfo=UTC)},
        ):
            self.assertFalse(review_authenticated_acceptance(**(params | changed)).passed)


class NativeAcceptanceObservationTests(unittest.TestCase):
    def _native(self):
        from copy import deepcopy
        from datetime import UTC, datetime

        repository = "madhurprayag1-cpu/qa-intelligence-hub"
        owner = {"login": "madhurprayag1-cpu"}
        repo = {"full_name": repository, "id": 99}
        workflow_path = ".github/workflows/requirement-delivery.yml"
        run = {
            "id": 10,
            "run_attempt": 2,
            "workflow_id": 40,
            "path": workflow_path,
            "event": "workflow_dispatch",
            "head_branch": "main",
            "head_sha": SHA,
            "actor": owner,
            "triggering_actor": owner,
            "repository": repo,
            "head_repository": repo,
            "status": "in_progress",
            "conclusion": None,
            "run_started_at": "2026-12-30T00:05:00Z",
        }
        job = {
            "id": 20,
            "run_id": 10,
            "run_attempt": 2,
            "name": "Independent acceptance",
            "head_sha": SHA,
            "head_branch": "main",
            "status": "completed",
            "conclusion": "success",
            "started_at": "2026-12-30T00:10:00Z",
            "completed_at": "2026-12-30T00:20:00Z",
        }
        artifact = {
            "id": 30,
            "name": "acceptance-10-2",
            "size_in_bytes": 1000,
            "expired": False,
            "digest": "sha256:" + "d" * 64,
            "created_at": "2026-12-30T00:19:00Z",
            "expires_at": "2026-12-31T00:19:00Z",
            "workflow_run": {
                "id": 10,
                "repository_id": 99,
                "head_repository_id": 99,
                "head_branch": "main",
                "head_sha": SHA,
            },
        }
        routes = {
            "/actions/runs/10": deepcopy(run),
            "/actions/runs/10/attempts/2": deepcopy(run),
            "/actions/workflows/40": {"id": 40, "path": workflow_path, "state": "active"},
            "/actions/runs/10/attempts/2/jobs?per_page=100&page=1": {"total_count": 1, "jobs": [job]},
            "/actions/runs/10/artifacts?per_page=100&page=1": {"total_count": 1, "artifacts": [deepcopy(artifact)]},
            "/actions/artifacts/30": deepcopy(artifact),
        }
        calls = []

        def transport(path):
            calls.append(path)
            return deepcopy(routes[path])

        params = dict(
            repository=repository,
            workflow_path=workflow_path,
            workflow_sha=SHA,
            run_id=10,
            run_attempt=2,
            job_name="Independent acceptance",
            artifact_name="acceptance-10-2",
            now=datetime(2026, 12, 30, 0, 30, tzinfo=UTC),
            read_json=transport,
        )
        return params, routes, calls

    def test_reads_native_run_job_workflow_artifact_and_exact_digest(self):
        from delivery.reviewer import observe_github_acceptance_run

        params, routes, calls = self._native()
        result = observe_github_acceptance_run(**params)
        self.assertEqual(result.run_id, 10)
        self.assertEqual(result.run_attempt, 2)
        self.assertEqual(result.job_id, 20)
        self.assertEqual(result.artifact_id, 30)
        self.assertEqual(result.artifact_sha256, "d" * 64)
        self.assertEqual(set(calls), set(routes))

    def test_wrong_native_run_authority_metadata_is_rejected(self):
        from delivery.reviewer import observe_github_acceptance_run

        for endpoint in ("/actions/runs/10", "/actions/runs/10/attempts/2"):
            for key, value in (
                ("event", "pull_request"),
                ("head_branch", "feature"),
                ("head_sha", "e" * 40),
                ("path", ".github/workflows/not-approved.yml"),
                ("run_attempt", 1),
                ("actor", {"login": "contributor"}),
                ("triggering_actor", {"login": "contributor"}),
                ("repository", {"full_name": "other/repo", "id": 98}),
                ("head_repository", {"full_name": "fork/repo", "id": 98}),
                ("status", "completed"),
                ("conclusion", "failure"),
            ):
                params, routes, _ = self._native()
                routes[endpoint][key] = value
                with self.subTest(endpoint=endpoint, key=key), self.assertRaises(ValueError):
                    observe_github_acceptance_run(**params)

    def test_untrusted_or_incomplete_job_and_artifact_lists_fail_closed(self):
        from delivery.reviewer import observe_github_acceptance_run

        jobs = "/actions/runs/10/attempts/2/jobs?per_page=100&page=1"
        artifacts = "/actions/runs/10/artifacts?per_page=100&page=1"
        for endpoint, key, value in (
            (jobs, "total_count", 101),
            (artifacts, "total_count", 2),
            (jobs, "jobs", []),
            (artifacts, "artifacts", []),
            ("/actions/workflows/40", "path", ".github/workflows/other.yml"),
        ):
            params, routes, _ = self._native()
            routes[endpoint][key] = value
            with self.subTest(endpoint=endpoint, key=key), self.assertRaises(ValueError):
                observe_github_acceptance_run(**params)
        for endpoint, collection in ((jobs, "jobs"), (artifacts, "artifacts")):
            params, routes, _ = self._native()
            routes[endpoint][collection].append(routes[endpoint][collection][0].copy())
            routes[endpoint]["total_count"] = 2
            with self.assertRaises(ValueError):
                observe_github_acceptance_run(**params)

    def test_wrong_job_attempt_and_artifact_provenance_or_expiry_block(self):
        from delivery.reviewer import observe_github_acceptance_run

        jobs = "/actions/runs/10/attempts/2/jobs?per_page=100&page=1"
        for key, value in (
            ("run_id", 11),
            ("run_attempt", 1),
            ("head_sha", "e" * 40),
            ("conclusion", "failure"),
            ("status", "in_progress"),
            ("completed_at", "2026-12-30T00:31:00Z"),
        ):
            params, routes, _ = self._native()
            routes[jobs]["jobs"][0][key] = value
            with self.subTest(key=key), self.assertRaises(ValueError):
                observe_github_acceptance_run(**params)
        for key, value in (
            ("expired", True),
            ("digest", ""),
            ("digest", "sha256:" + "e" * 64),
            ("created_at", "2026-12-30T00:01:00Z"),
            ("workflow_run", {"id": 11}),
            ("size_in_bytes", 4_000_001),
        ):
            params, routes, _ = self._native()
            routes["/actions/artifacts/30"][key] = value
            with self.subTest(key=key), self.assertRaises(ValueError):
                observe_github_acceptance_run(**params)
        params, routes, _ = self._native()
        del routes["/actions/artifacts/30"]
        with self.assertRaises(ValueError):
            observe_github_acceptance_run(**params)
