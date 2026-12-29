import unittest
from delivery.github_app import DraftPR, draft_pr_request


class GitHubAppTests(unittest.TestCase):
    def test_draft_pr_request_is_not_merge_or_release(self):
        p = DraftPR(
            repository="owner/repo",
            head="agent/qa-engine-agent/delivery-17",
            expected_head_sha="a" * 40,
            expected_base_sha="b" * 40,
            title="Synthetic test",
            body="Evidence",
        )
        request = draft_pr_request(p, observed_base_sha="b" * 40, observed_head_sha="a" * 40)
        self.assertTrue(request["draft"])
        self.assertEqual(request["base"], "main")
        self.assertEqual(request["head"], p.head)
        with self.assertRaises(ValueError):
            draft_pr_request(p, observed_base_sha="c" * 40, observed_head_sha="a" * 40)

    def test_protected_head_rejected(self):
        p = DraftPR(
            repository="owner/repo",
            head="main",
            expected_head_sha="a" * 40,
            expected_base_sha="b" * 40,
            title="Synthetic test",
            body="Evidence",
        )
        with self.assertRaises(ValueError):
            draft_pr_request(p, observed_base_sha="b" * 40, observed_head_sha="a" * 40)
