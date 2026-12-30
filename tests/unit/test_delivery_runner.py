import tempfile
import unittest
from pathlib import Path
from delivery.runner import checked_path, validate_changes, evaluate_junit

SHA = "a" * 40


class RunnerTests(unittest.TestCase):
    def test_changes_only_exact_paths(self):
        self.assertEqual(
            validate_changes(["tests/unit/test_demo.py"], ["tests/unit/test_demo.py"]), ("tests/unit/test_demo.py",)
        )
        with self.assertRaises(ValueError):
            validate_changes(["tests/unit/test_demo.py", "AGENTS.md"], ["tests/unit/test_demo.py"])
        with self.assertRaises(ValueError):
            validate_changes([], ["tests/unit/test_demo.py"])

    def test_reject_symlink_and_parent_escape(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "tests").mkdir()
            (root / "tests" / "unit").symlink_to(root.parent, target_is_directory=True)
            with self.assertRaises(ValueError):
                checked_path(root, "tests/unit/test_demo.py")

    def test_zero_failed_skipped_or_error_is_not_pass(self):
        for xml in (
            '<testsuite tests="0"/>',
            '<testsuite><testcase name="x"><failure/></testcase></testsuite>',
            '<testsuite><testcase name="x"><skipped/></testcase></testsuite>',
            '<testsuite><testcase name="x"><error/></testcase></testsuite>',
        ):
            with self.subTest(xml=xml):
                evidence = evaluate_junit(xml.encode(), revision=SHA, run_id="run-1", exit_code=0)
                self.assertFalse(evidence.passed)

    def test_evidence_binds_exact_revision_and_report(self):
        e = evaluate_junit(b'<testsuite><testcase name="x"/></testsuite>', revision=SHA, run_id="run-1", exit_code=0)
        self.assertTrue(e.passed)
        self.assertEqual(e.revision, SHA)
        self.assertEqual(e.total, 1)
        self.assertEqual(len(e.report_digest), 64)
        self.assertFalse(
            evaluate_junit(
                b'<testsuite><testcase name="x"/></testsuite>', revision=SHA, run_id="run-1", exit_code=1
            ).passed
        )

    def test_patch_proposal_rejects_out_of_scope_and_size(self):
        from delivery.runner import FileChange, PatchProposal, validate_proposal

        allowed = ("tests/unit/test_demo.py",)
        self.assertEqual(
            validate_proposal(PatchProposal((FileChange(allowed[0], "print(1)"),)), allowed, max_bytes=100), allowed
        )
        with self.assertRaises(ValueError):
            validate_proposal(PatchProposal((FileChange("AGENTS.md", "oops"),)), allowed, max_bytes=100)
        with self.assertRaises(ValueError):
            validate_proposal(PatchProposal((FileChange(allowed[0], "x" * 101),)), allowed, max_bytes=100)

    def test_focused_runner_fixed_argv_and_environment(self):
        from delivery.runner import run_focused_pytest, SandboxTestResult

        def sandbox(argv, *, cwd, env, timeout_seconds):
            self.assertEqual(
                argv,
                (
                    "python",
                    "-m",
                    "pytest",
                    "-q",
                    "-p",
                    "no:cacheprovider",
                    "--junitxml=.delivery-test.xml",
                    "tests/unit/test_demo.py",
                ),
            )
            self.assertEqual(env, {"PYTHONDONTWRITEBYTECODE": "1", "PYTHONNOUSERSITE": "1"})
            self.assertEqual(timeout_seconds, 10)
            self.assertEqual(cwd, Path("/isolated"))
            return SandboxTestResult(SHA, "run-1", b'<testsuite><testcase name="x"/></testsuite>', 0)

        result = run_focused_pytest(
            Path("/isolated"), ("tests/unit/test_demo.py",), sandbox=sandbox, expected_revision=SHA, timeout_seconds=10
        )
        self.assertTrue(result.passed)
        with self.assertRaises(ValueError):
            run_focused_pytest(
                Path("/isolated"),
                ("frontend/src/demo.tsx",),
                sandbox=sandbox,
                expected_revision=SHA,
                timeout_seconds=10,
            )

    def test_rejects_contradictory_counts_and_utf16_xml(self):
        for report in (
            b'<testsuite tests="2"><testcase name="x"/></testsuite>',
            '<?xml version="1.0" encoding="UTF-16"?><!DOCTYPE x [<!ENTITY y "x">]><testsuite><testcase name="&y;"/></testsuite>'.encode(
                "utf-16"
            ),
        ):
            with self.subTest(report=report), self.assertRaises(ValueError):
                evaluate_junit(report, revision=SHA, run_id="r1", exit_code=0)

    def test_evidence_preserves_exact_case_identity(self):
        report = b'<testsuite><testcase classname="unit.trusted" name="first"/><testcase classname="unit.trusted" name="second"/></testsuite>'
        evidence = evaluate_junit(report, revision=SHA, run_id="trusted-run", exit_code=0)
        self.assertEqual(evidence.case_ids, (("unit.trusted", "first"), ("unit.trusted", "second")))
