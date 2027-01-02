import unittest

from delivery.frozen_tests import check_dev_diff, freeze, verify_frozen

FILES = {"tests/unit/test_a.py": b"def test_a():\n    assert 1\n", "tests/ui/a.spec.ts": b"test('a', () => {})\n"}
APPROVED = ("frontend/src/a.tsx", "tests/unit/test_a.py", "tests/ui/a.spec.ts")


class FreezeTests(unittest.TestCase):
    def test_same_input_same_digest(self):
        self.assertEqual(freeze("d1", FILES).digest, freeze("d1", dict(reversed(FILES.items()))).digest)

    def test_digest_binds_analysis_and_bytes(self):
        base = freeze("d1", FILES).digest
        self.assertNotEqual(base, freeze("d2", FILES).digest)
        self.assertNotEqual(base, freeze("d1", {**FILES, "tests/unit/test_a.py": b"changed"}).digest)

    def test_frontend_unit_tests_can_be_frozen_but_source_cannot(self):
        ok = "frontend/src/components/A.test.tsx"
        self.assertTrue(freeze("d1", {ok: b"x"}).files)
        for bad in ("frontend/src/components/A.tsx", "frontend/src/../x.test.ts", "frontend/other/A.test.ts"):
            with self.subTest(path=bad):
                with self.assertRaises(ValueError):
                    freeze("d1", {bad: b"x"})

    def test_rejects_bad_inputs(self):
        for files in ({}, {"src/a.py": b"x"}, {"tests/../x.py": b"x"}, {"tests/a.py": b""}, {"tests/a.py": "text"}):
            with self.subTest(files=files):
                with self.assertRaises(ValueError):
                    freeze("d1", files)
        with self.assertRaises(ValueError):
            freeze("", FILES)

    def test_verify_detects_change_and_removal(self):
        frozen = freeze("d1", FILES)
        self.assertEqual(verify_frozen(frozen, FILES), ())
        self.assertTrue(verify_frozen(frozen, {**FILES, "tests/unit/test_a.py": b"x"}))
        self.assertTrue(verify_frozen(frozen, {"tests/ui/a.spec.ts": FILES["tests/ui/a.spec.ts"]}))


class DevDiffTests(unittest.TestCase):
    def setUp(self):
        self.frozen = freeze("d1", FILES)

    def test_code_only_diff_passes(self):
        self.assertEqual(check_dev_diff(self.frozen, ["frontend/src/a.tsx"], APPROVED), ())

    def test_editing_frozen_test_is_rejected(self):
        problems = check_dev_diff(self.frozen, ["frontend/src/a.tsx", "tests/unit/test_a.py"], APPROVED)
        self.assertTrue(any("frozen test" in p for p in problems))

    def test_out_of_scope_and_protected_paths_are_rejected(self):
        self.assertTrue(check_dev_diff(self.frozen, ["frontend/src/b.tsx"], APPROVED))
        self.assertTrue(check_dev_diff(self.frozen, [".github/workflows/ci.yml"], (".github/workflows/ci.yml",)))

    def test_empty_diff_is_rejected(self):
        self.assertTrue(check_dev_diff(self.frozen, [], APPROVED))


if __name__ == "__main__":
    unittest.main()
