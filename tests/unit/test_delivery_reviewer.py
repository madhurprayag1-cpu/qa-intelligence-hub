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
