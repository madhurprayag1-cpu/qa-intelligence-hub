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
