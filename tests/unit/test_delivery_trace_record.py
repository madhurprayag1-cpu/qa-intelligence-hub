import dataclasses
import unittest

from delivery.analysis import analyse
from delivery.frozen_tests import freeze
from delivery.trace_record import Review, TraceInput, gate
from test_delivery_analysis import req

HEAD = "b" * 40


def good(**over):
    analysis = analyse(req())
    frozen = freeze(analysis.digest, {"tests/unit/test_a.py": b"x"})
    base = TraceInput(
        analysis=analysis,
        frozen=frozen,
        criterion_tests={"AC1": ("tests/unit/test_a.py::t1",), "AC2": ("tests/unit/test_a.py::t2",)},
        test_results={"tests/unit/test_a.py::t1": "passed", "tests/unit/test_a.py::t2": "passed"},
        head_sha=HEAD,
        final_paths=("frontend/src/demo.tsx", "tests/ui/demo.spec.ts"),
        final_diff_lines=50,
        analyst_id="a1",
        test_author_id="t1",
        developer_id="d1",
        review=Review("r1", "approve", HEAD),
    )
    return dataclasses.replace(base, **over)


class GateTests(unittest.TestCase):
    def test_complete_record_has_no_blockers(self):
        self.assertEqual(gate(good()), ())

    def test_criterion_without_test_blocks(self):
        rec = good(criterion_tests={"AC1": ("tests/unit/test_a.py::t1",)})
        self.assertTrue(any("AC2 has no test" in b for b in gate(rec)))

    def test_failed_skipped_and_unrun_tests_block(self):
        for status in ("failed", "skipped", "xfailed", None):
            with self.subTest(status=status):
                results = (
                    {"tests/unit/test_a.py::t1": "passed"}
                    if status is None
                    else {"tests/unit/test_a.py::t1": "passed", "tests/unit/test_a.py::t2": status}
                )
                self.assertTrue(gate(good(test_results=results)))

    def test_unknown_criterion_mapping_blocks(self):
        rec = good(
            criterion_tests={
                "AC1": ("tests/unit/test_a.py::t1",),
                "AC2": ("tests/unit/test_a.py::t2",),
                "AC9": ("tests/unit/test_a.py::t3",),
            }
        )
        self.assertTrue(any("AC9" in b for b in gate(rec)))

    def test_frozen_tests_from_other_analysis_block(self):
        other = freeze("different", {"tests/unit/test_a.py": b"x"})
        self.assertTrue(any("different analysis" in b for b in gate(good(frozen=other))))

    def test_blocking_questions_block(self):
        rec = good(analysis=analyse(req(criteria="- It should be fast and nice")))
        self.assertTrue(any("blocking questions" in b for b in gate(rec)))

    def test_roles_must_be_distinct(self):
        self.assertTrue(any("different agents" in b for b in gate(good(developer_id="t1"))))
        self.assertTrue(any("identity" in b for b in gate(good(analyst_id=""))))

    def test_review_rules(self):
        self.assertTrue(any("no independent review" in b for b in gate(good(review=None))))
        self.assertTrue(any("not independent" in b for b in gate(good(review=Review("d1", "approve", HEAD)))))
        self.assertTrue(any("did not approve" in b for b in gate(good(review=Review("r1", "changes", HEAD)))))
        self.assertTrue(any("different head" in b for b in gate(good(review=Review("r1", "approve", "c" * 40)))))

    def test_tier_rising_after_development_blocks(self):
        rec = good(final_paths=("frontend/src/demo.tsx", "backend/migrations/versions/x.py"))
        self.assertTrue(any("tier rose" in b for b in gate(rec)))

    def test_large_diff_needs_owner(self):
        rec = good(final_diff_lines=401)
        self.assertTrue(any("tier rose" in b for b in gate(rec)))

    def test_tier2_needs_owner_approval_of_exact_head(self):
        analysis = analyse(req(problem="Show the refund status."))
        rec = good(analysis=analysis, frozen=freeze(analysis.digest, {"tests/unit/test_a.py": b"x"}))
        self.assertTrue(any("tier 2 needs owner approval" in b for b in gate(rec)))
        self.assertTrue(any("tier 2" in b for b in gate(dataclasses.replace(rec, owner_approved_head_sha="c" * 40))))
        self.assertEqual(gate(dataclasses.replace(rec, owner_approved_head_sha=HEAD)), ())

    def test_tier3_is_never_automatic(self):
        rec = good(final_paths=(".env",))
        self.assertTrue(any("tier 3" in b for b in gate(dataclasses.replace(rec, owner_approved_head_sha=HEAD))))

    def test_missing_head_sha_blocks_even_when_review_matches(self):
        rec = good(head_sha="", review=Review("r1", "approve", ""))
        self.assertTrue(any("head SHA" in b for b in gate(rec)))
        self.assertTrue(any("different head" in b for b in gate(rec)))

    def test_unmapped_unsuccessful_result_blocks(self):
        for status in ("failed", "skipped", "xfailed"):
            with self.subTest(status=status):
                rec = good(
                    test_results={
                        "tests/unit/test_a.py::t1": "passed",
                        "tests/unit/test_a.py::t2": "passed",
                        "extra": status,
                    }
                )
                self.assertTrue(any("extra" in b for b in gate(rec)))

    def test_cosmetic_tier0_path_completes_only_with_final_verification(self):
        css = "frontend/src/components/NotFoundView.css"
        analysis = analyse(req(paths=(css,)), cosmetic_verified=True)
        self.assertEqual(analysis.tier.tier, 0)
        rec = good(
            analysis=analysis,
            frozen=freeze(analysis.digest, {"tests/unit/test_a.py": b"x"}),
            final_paths=(css,),
        )
        self.assertTrue(any("tier rose" in b for b in gate(rec)))
        self.assertEqual(gate(dataclasses.replace(rec, final_cosmetic_verified=True)), ())


if __name__ == "__main__":
    unittest.main()
