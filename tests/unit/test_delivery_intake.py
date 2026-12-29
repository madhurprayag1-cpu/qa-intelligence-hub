import unittest
from delivery.intake import parse_issue

SHA = "a" * 40
REPO = "owner/repo"
PATHS = ("frontend/src/demo.tsx", "tests/ui/demo.spec.ts")


def event():
    return {
        "repository": {"full_name": REPO},
        "sender": {"login": "owner"},
        "issue": {
            "number": 17,
            "state": "open",
            "user": {"login": "owner"},
            "body": "### Problem statement\nNeed a demo.\n### Proposed behavior\nShow demo.\n### Testable acceptance criteria\n- Shows demo\n- Handles empty data\n### Risks and dependencies\nNone.",
        },
    }


def parse(payload=None, **kwargs):
    params = dict(repository=REPO, trusted_owner="owner", base_sha=SHA, approved_paths=PATHS)
    params.update(kwargs)
    return parse_issue(payload or event(), **params)


class IntakeTests(unittest.TestCase):
    def test_stable_digest_and_criteria(self):
        x = parse()
        self.assertEqual(x.issue_number, 17)
        self.assertEqual(x.acceptance_criteria, ("Shows demo", "Handles empty data"))
        self.assertEqual(x.digest, parse().digest)
        self.assertNotEqual(x.digest, parse(base_sha="b" * 40).digest)

    def test_untrusted_or_incomplete_intake(self):
        for field in ("sender", "user", "repo", "body", "closed"):
            with self.subTest(field=field):
                e = event()
                if field == "sender":
                    e["sender"]["login"] = "stranger"
                if field == "user":
                    e["issue"]["user"]["login"] = "stranger"
                if field == "repo":
                    e["repository"]["full_name"] = "stranger/repo"
                if field == "body":
                    e["issue"]["body"] = "Unstructured prompt"
                if field == "closed":
                    e["issue"]["state"] = "closed"
                with self.assertRaises(ValueError):
                    parse(e)

    def test_protected_or_escaping_paths(self):
        for path in (
            "../outside",
            "/etc/passwd",
            ".github/workflows/ci.yml",
            "AGENTS.md",
            "requirements.txt",
            "backend/app/.env",
            "qa-engine/delivery/intake.py",
            "frontend/src/generated/api-types.ts",
        ):
            with self.subTest(path=path), self.assertRaises(ValueError):
                parse(approved_paths=(path,))
