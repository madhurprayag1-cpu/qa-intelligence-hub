import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from delivery.pipeline import BAD_INPUT, BLOCKED, NEEDS_OWNER, OK, main

REPO = "owner/repo"
GOOD = (
    "- Given a long path, When the view renders, Then the path shown is at most 80 characters\n"
    "- Given an empty path, When the view renders, Then the path shown is /"
)
SRC, TEST = "frontend/src/components/A.tsx", "frontend/src/components/A.more.test.tsx"


def issue_file(directory: Path, criteria=GOOD, problem="Show long paths safely.") -> str:
    body = (
        f"### Problem statement\n{problem}\n### Proposed behavior\nCut long paths.\n"
        f"### Testable acceptance criteria\n{criteria}\n### Risks and dependencies\nNone."
    )
    event = {
        "repository": {"full_name": REPO},
        "sender": {"login": "owner"},
        "issue": {"number": 9, "state": "open", "user": {"login": "owner"}, "body": body},
    }
    path = directory / "issue.json"
    path.write_text(json.dumps(event))
    return str(path)


def git(repo: Path, *argv: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *argv], capture_output=True, text=True, check=True).stdout.strip()


class PipelineTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dir = Path(self._tmp.name)
        self.out = self.dir / "out"
        self.repo = self.dir / "repo"
        (self.repo / "frontend/src/components").mkdir(parents=True)
        git(self.repo, "init", "-q")
        git(self.repo, "config", "user.email", "a@example.com")
        git(self.repo, "config", "user.name", "a")
        (self.repo / SRC).write_text("old\n")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-qm", "base")
        self.base = git(self.repo, "rev-parse", "HEAD")

    def common(self, criteria=GOOD, problem="Show long paths safely."):
        return [
            "--issue-json", issue_file(self.dir, criteria, problem), "--repository", REPO, "--owner", "owner",
            "--base-sha", self.base, "--paths", SRC, TEST, "--out", str(self.out),
        ]  # fmt: skip

    def commit(self, files: dict[str, str]):
        for path, text in files.items():
            (self.repo / path).write_text(text)
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-qm", "work")

    def test_analyse_ok_and_record(self):
        self.assertEqual(main(["analyse", *self.common()]), OK)
        record = json.loads((self.out / "analysis.json").read_text())
        self.assertEqual(record["tier"], 1)
        self.assertEqual([c[0] for c in record["criteria"]], ["AC1", "AC2"])

    def test_analyse_blocks_vague_and_sends_sensitive_to_owner(self):
        self.assertEqual(main(["analyse", *self.common(criteria="- It should be fast and nice")]), BLOCKED)
        self.assertEqual(main(["analyse", *self.common(problem="Show the refund status.")]), NEEDS_OWNER)

    def test_backend_paths_need_a_routing_receipt(self):
        from dataclasses import asdict

        from delivery.domain_router import lock_routing, suggest_domains

        problem = "Telecom voicemail policy needs a synthetic knowledge document."
        route = asdict(lock_routing(problem, suggest_domains(problem).digest, primary_domain="telecom", override=True))
        receipt = self.dir / "route.json"
        receipt.write_text(json.dumps(route))
        paths = ["domains/telecom/knowledge.py", "tests/domains/telecom/test_telecom_voicemail.py"]
        args = [
            "--issue-json", issue_file(self.dir, GOOD, problem), "--repository", REPO, "--owner", "owner",
            "--base-sha", self.base, "--paths", *paths, "--out", str(self.out),
        ]  # fmt: skip
        self.assertEqual(main(["analyse", *args]), BAD_INPUT)  # no receipt: legacy scope refuses backend paths
        self.assertEqual(main(["analyse", *args, "--routing-receipt", str(receipt)]), OK)
        self.assertEqual(json.loads((self.out / "analysis.json").read_text())["tier"], 1)

    def test_bad_input_is_exit_2(self):
        args = self.common()
        args[args.index("--owner") + 1] = "someone-else"
        self.assertEqual(main(["analyse", *args]), BAD_INPUT)

    def test_full_chain_and_frozen_test_edit_is_caught(self):
        self.assertEqual(main(["analyse", *self.common()]), OK)
        self.commit({TEST: "test('a', () => {})\n"})
        frozen_at = git(self.repo, "rev-parse", "HEAD")
        self.assertEqual(main(["freeze", *self.common(), "--repo", str(self.repo), "--test-files", TEST]), OK)
        # developer commit changes only the source file
        self.commit({SRC: "new\n"})
        self.assertEqual(main(["check-diff", *self.common(), "--repo", str(self.repo)]), OK)
        head = git(self.repo, "rev-parse", "HEAD")
        files = {
            "results": {"tested_sha": head, "results": {f"{TEST}::t1": "passed", f"{TEST}::t2": "passed"}},
            "map": {"AC1": [f"{TEST}::t1"], "AC2": [f"{TEST}::t2"]},
            "roles": {"analyst": "a", "test_author": "t", "developer": "d"},
            "review": {"reviewer_id": "r", "verdict": "approve", "head_sha": head},
        }
        for name, data in files.items():
            (self.dir / f"{name}.json").write_text(json.dumps(data))
        gate_args = [
            "gate", *self.common(), "--repo", str(self.repo),
            "--results", str(self.dir / "results.json"), "--criterion-tests", str(self.dir / "map.json"),
            "--roles", str(self.dir / "roles.json"), "--review", str(self.dir / "review.json"),
        ]  # fmt: skip
        self.assertEqual(main(gate_args), OK)
        record = json.loads((self.out / "gate.json").read_text())
        self.assertEqual((record["head_sha"], record["blockers"]), (head, []))
        self.assertNotEqual(frozen_at, head)
        # A weakened frozen test after review is caught by the gate too.
        self.commit({TEST: "test('a', () => { /* weakened */ })\n"})
        self.assertEqual(main(gate_args), BLOCKED)

    def test_freeze_refuses_an_uncommitted_test_file(self):
        self.assertEqual(main(["analyse", *self.common()]), OK)
        (self.repo / TEST).parent.mkdir(parents=True, exist_ok=True)
        (self.repo / TEST).write_text("test('a', () => {})\n")  # written but not committed
        self.assertEqual(main(["freeze", *self.common(), "--repo", str(self.repo), "--test-files", TEST]), BAD_INPUT)

    def test_gate_rejects_results_that_do_not_cover_the_frozen_test_file(self):
        self.assertEqual(main(["analyse", *self.common()]), OK)
        self.commit({TEST: "test('a', () => {})\n"})
        self.assertEqual(main(["freeze", *self.common(), "--repo", str(self.repo), "--test-files", TEST]), OK)
        self.commit({SRC: "new\n"})
        head = git(self.repo, "rev-parse", "HEAD")
        self.write("map", {"AC1": ["unrelated::ok"], "AC2": ["unrelated::ok"]})
        self.write("roles", {"analyst": "a", "test_author": "t", "developer": "d"})
        self.write("review", {"reviewer_id": "r", "verdict": "approve", "head_sha": head})
        self.write("results", {"tested_sha": head, "results": {"unrelated::ok": "passed"}})
        gate_args = [
            "gate", *self.common(), "--repo", str(self.repo), "--criterion-tests", str(self.dir / "map.json"),
            "--roles", str(self.dir / "roles.json"), "--review", str(self.dir / "review.json"),
            "--results", str(self.dir / "results.json"),
        ]  # fmt: skip
        self.assertEqual(main(gate_args), BLOCKED)
        blockers = json.loads((self.out / "gate.json").read_text())["blockers"]
        self.assertTrue(any("no mapped test result" in b for b in blockers))

    def test_gate_rejects_results_and_unapproved_files_before_the_freeze(self):
        self.assertEqual(main(["analyse", *self.common()]), OK)
        self.commit({TEST: "test('a', () => {})\n", "frontend/src/components/Unapproved.tsx": "x\n"})
        self.assertEqual(main(["freeze", *self.common(), "--repo", str(self.repo), "--test-files", TEST]), OK)
        self.commit({SRC: "new\n"})
        head = git(self.repo, "rev-parse", "HEAD")
        maps = {"AC1": [f"{TEST}::t1"], "AC2": [f"{TEST}::t2"]}
        ok = {f"{TEST}::t1": "passed", f"{TEST}::t2": "passed"}
        self.write("map", maps)
        self.write("roles", {"analyst": "a", "test_author": "t", "developer": "d"})
        self.write("review", {"reviewer_id": "r", "verdict": "approve", "head_sha": head})
        gate_args = [
            "gate", *self.common(), "--repo", str(self.repo), "--criterion-tests", str(self.dir / "map.json"),
            "--roles", str(self.dir / "roles.json"), "--review", str(self.dir / "review.json"),
            "--results", str(self.dir / "results.json"),
        ]  # fmt: skip
        self.write("results", {"tested_sha": head, "results": ok})
        self.assertEqual(main(gate_args), BLOCKED)  # Unapproved.tsx came in before the freeze
        blockers = json.loads((self.out / "gate.json").read_text())["blockers"]
        self.assertTrue(any("Unapproved.tsx" in b for b in blockers))
        self.write("results", {"tested_sha": "e" * 40, "results": ok})
        main(gate_args)
        blockers = json.loads((self.out / "gate.json").read_text())["blockers"]
        self.assertTrue(any("different revision" in b for b in blockers))
        self.write("results", ok)  # old format without a tested revision
        self.assertEqual(main(gate_args), BAD_INPUT)

    def test_regenerated_catalog_is_allowed_after_the_developer_commit(self):
        (self.repo / "tests/catalog").mkdir(parents=True)
        self.assertEqual(main(["analyse", *self.common()]), OK)
        self.commit({TEST: "test('a', () => {})\n"})
        self.assertEqual(main(["freeze", *self.common(), "--repo", str(self.repo), "--test-files", TEST]), OK)
        self.commit({SRC: "new\n", "tests/catalog/master_catalog.json": "{}\n"})
        self.assertEqual(main(["check-diff", *self.common(), "--repo", str(self.repo)]), OK)

    def write(self, name, data):
        (self.dir / f"{name}.json").write_text(json.dumps(data))

    def test_check_diff_rejects_edit_of_frozen_test(self):
        self.commit({TEST: "test('a', () => {})\n"})
        self.assertEqual(main(["analyse", *self.common()]), OK)
        self.assertEqual(main(["freeze", *self.common(), "--repo", str(self.repo), "--test-files", TEST]), OK)
        self.commit({TEST: "test('a', () => { /* weakened */ })\n"})
        self.assertEqual(main(["check-diff", *self.common(), "--repo", str(self.repo)]), BLOCKED)

    def test_rename_of_an_unapproved_source_into_approved_scope_is_caught(self):
        self.assertEqual(main(["analyse", *self.common()]), OK)
        git(self.repo, "rm", "-q", SRC)
        (self.repo / SRC).parent.mkdir(parents=True, exist_ok=True)
        self.commit({TEST: "test('a', () => {})\n", "frontend/src/auth.tsx": "old\n"})
        self.assertEqual(main(["freeze", *self.common(), "--repo", str(self.repo), "--test-files", TEST]), OK)
        git(self.repo, "mv", "frontend/src/auth.tsx", SRC)
        git(self.repo, "commit", "-qm", "rename")
        self.assertEqual(
            main(["check-diff", *self.common(), "--repo", str(self.repo)]), BLOCKED
        )  # the removed auth.tsx is outside the approved paths


if __name__ == "__main__":
    unittest.main()
