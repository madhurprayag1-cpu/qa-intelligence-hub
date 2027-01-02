import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from delivery.release_tier import OWNER_ID, change_between, decide, has_owner_approval, main

SHA = "a" * 40


def comment(body, uid=OWNER_ID, created="2027-01-02T10:00:00Z", updated="2027-01-02T10:00:00Z"):
    return {"body": body, "user": {"id": uid}, "created_at": created, "updated_at": updated}


class ApprovalTests(unittest.TestCase):
    def test_exact_unedited_owner_comment_approves(self):
        self.assertTrue(has_owner_approval([comment(f"ok\nAPPROVE-RELEASE {SHA}\n")], SHA))

    def test_other_sha_other_user_edited_or_malformed_do_not(self):
        cases = [
            comment(f"APPROVE-RELEASE {'b' * 40}"),
            comment(f"APPROVE-RELEASE {SHA}", uid=1),
            comment(f"APPROVE-RELEASE {SHA}", updated="2027-01-02T11:00:00Z"),
            comment(f"please APPROVE-RELEASE {SHA}"),
            comment(f"APPROVE-RELEASE {SHA[:39]}"),
            {"body": f"APPROVE-RELEASE {SHA}"},
            {"body": 5, "user": {"id": OWNER_ID}, "created_at": "x", "updated_at": "x"},
        ]
        for c in cases:
            with self.subTest(c=c):
                self.assertFalse(has_owner_approval([c], SHA))
        for bad in (None, "text", {}, [None]):
            self.assertFalse(has_owner_approval(bad, SHA))

    def test_user_id_must_be_an_int(self):
        self.assertFalse(has_owner_approval([comment(f"APPROVE-RELEASE {SHA}", uid=str(OWNER_ID))], SHA))
        self.assertFalse(has_owner_approval([comment(f"APPROVE-RELEASE {SHA}", uid=float(OWNER_ID))], SHA))


class DecideTests(unittest.TestCase):
    def test_tier_0_and_1_pass_without_approval(self):
        self.assertTrue(decide(("README.md",), 5, [], SHA)[0])
        self.assertTrue(decide(("frontend/src/a.tsx", "tests/unit/test_a.py"), 50, [], SHA)[0])

    def test_tier_2_blocks_without_and_passes_with_exact_approval(self):
        paths = ("backend/migrations/versions/x.py",)
        self.assertEqual(decide(paths, 10, [], SHA)[:2], (False, 2))
        self.assertEqual(decide(paths, 10, [comment(f"APPROVE-RELEASE {'b' * 40}")], SHA)[:2], (False, 2))
        self.assertEqual(decide(paths, 10, [comment(f"APPROVE-RELEASE {SHA}")], SHA)[:2], (True, 2))

    def test_unknown_path_and_big_diff_are_tier_2(self):
        self.assertFalse(decide(("somewhere/new.txt",), 1, [], SHA)[0])
        self.assertFalse(decide(("frontend/src/a.tsx",), 401, [], SHA)[0])

    def test_tier_3_never_passes_even_with_approval(self):
        ok, tier, _ = decide((".env",), 1, [comment(f"APPROVE-RELEASE {SHA}")], SHA)
        self.assertEqual((ok, tier), (False, 3))


def git(repo, *argv):
    return subprocess.run(["git", "-C", str(repo), *argv], capture_output=True, text=True, check=True).stdout.strip()


class GitTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dir = Path(self._tmp.name)
        self.repo = self.dir / "r"
        self.repo.mkdir()
        git(self.repo, "init", "-q")
        git(self.repo, "config", "user.email", "a@example.com")
        git(self.repo, "config", "user.name", "a")
        (self.repo / "README.md").write_text("a\n")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-qm", "one")
        self.prev = git(self.repo, "rev-parse", "HEAD")

    def commit(self, rel, text="x\n"):
        path = self.repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-qm", "two")
        return git(self.repo, "rev-parse", "HEAD")

    def run_main(self, candidate, comments=None):
        args = ["--repo", str(self.repo), "--previous", self.prev, "--candidate", candidate]
        if comments is not None:
            f = self.dir / "c.json"
            f.write_text(json.dumps(comments))
            args += ["--comments-json", str(f)]
        return main(args)

    def test_coalesced_commits_are_all_classified(self):
        self.commit("frontend/src/a.tsx")
        cand = self.commit(".github/workflows/x.yml")
        paths, lines = change_between(self.repo, self.prev, cand)
        self.assertEqual(set(paths), {"frontend/src/a.tsx", ".github/workflows/x.yml"})
        self.assertEqual(self.run_main(cand, []), 1)
        self.assertEqual(self.run_main(cand, [comment(f"APPROVE-RELEASE {cand}")]), 0)

    def test_tier_1_change_passes(self):
        self.assertEqual(self.run_main(self.commit("frontend/src/a.tsx")), 0)

    def test_candidate_equal_to_serving_revision_is_allowed(self):
        cand = self.commit("frontend/src/a.tsx")
        self.assertEqual(main(["--repo", str(self.repo), "--previous", cand, "--candidate", cand]), 0)

    def test_bad_input_fails_closed(self):
        cand = self.commit("frontend/src/a.tsx")
        self.assertEqual(main(["--repo", str(self.repo), "--previous", "abc", "--candidate", cand]), 1)
        self.assertEqual(main(["--repo", str(self.repo), "--previous", "abc", "--candidate", "abc"]), 1)
        self.assertEqual(main(["--repo", str(self.repo), "--previous", "f" * 40, "--candidate", cand]), 1)
        (self.dir / "bad.json").write_text("{not json")
        self.assertEqual(
            main(
                [
                    "--repo",
                    str(self.repo),
                    "--previous",
                    self.prev,
                    "--candidate",
                    cand,
                    "--comments-json",
                    str(self.dir / "bad.json"),
                ]
            ),
            1,
        )

    def test_previous_must_be_ancestor(self):
        git(self.repo, "checkout", "-q", "-b", "other")
        other = self.commit("frontend/src/b.tsx")
        git(self.repo, "checkout", "-q", "-")
        cand = self.commit("frontend/src/a.tsx")
        self.prev = other
        self.assertEqual(self.run_main(cand), 1)


if __name__ == "__main__":
    unittest.main()
