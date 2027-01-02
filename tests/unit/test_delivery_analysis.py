import unittest

from delivery.analysis import MAX_DIFF_LINES, analyse, classify, classify_paths
from delivery.intake import parse_issue

SHA = "a" * 40
REPO = "owner/repo"
PATHS = ("frontend/src/demo.tsx", "tests/ui/demo.spec.ts")
GOOD = (
    "- Given a list of flights, When the user opens the page, Then the list is shown\n"
    "- Given no flights, When the user opens the page, Then an empty message is shown"
)


def req(criteria=GOOD, problem="Need a demo.", behavior="Show demo.", risks="None.", paths=PATHS):
    body = (
        f"### Problem statement\n{problem}\n### Proposed behavior\n{behavior}\n"
        f"### Testable acceptance criteria\n{criteria}\n### Risks and dependencies\n{risks}"
    )
    event = {
        "repository": {"full_name": REPO},
        "sender": {"login": "owner"},
        "issue": {"number": 7, "state": "open", "user": {"login": "owner"}, "body": body},
    }
    return parse_issue(event, repository=REPO, trusted_owner="owner", base_sha=SHA, approved_paths=paths)


class PathTierTests(unittest.TestCase):
    def test_routine_doc_is_tier0(self):
        self.assertEqual(classify_paths(["README.md"]).tier, 0)

    def test_presentation_css_needs_cosmetic_proof(self):
        css = "frontend/src/components/NotFoundView.css"
        self.assertEqual(classify_paths([css]).tier, 1)
        self.assertEqual(classify_paths([css], cosmetic_verified=True).tier, 0)

    def test_ui_and_tests_are_tier1(self):
        self.assertEqual(classify_paths(["frontend/src/a.tsx", "tests/unit/test_a.py"]).tier, 1)

    def test_highest_tier_wins(self):
        self.assertEqual(classify_paths(["README.md", "backend/migrations/versions/x.py"]).tier, 2)

    def test_protected_paths_are_tier2(self):
        for path in (
            ".github/workflows/ci.yml",
            "QUALITY_GATE.md",
            ".qa/openapi-baseline.json",
            "backend/app/core/auth.py",
            "qa-engine/quality_gate.py",
            "package.json",
            "tests/conftest.py",
            "tests/unit/conftest.py",
            "frontend/src/generated/api-types.ts",
            "frontend/src/components/LoginForm.tsx",
        ):
            with self.subTest(path=path):
                self.assertEqual(classify_paths([path]).tier, 2)

    def test_unknown_and_invalid_paths_fail_upward(self):
        for path in ("somewhere/new.txt", "../etc/passwd", "/abs/path.py", ""):
            with self.subTest(path=path):
                self.assertGreaterEqual(classify_paths([path]).tier, 2)
        self.assertEqual(classify_paths([]).tier, 2)

    def test_secret_files_are_tier3(self):
        for path in (".env", "backend/.env.local", "keys/server.pem", "backend/vercel_migrate.py"):
            with self.subTest(path=path):
                self.assertEqual(classify_paths([path]).tier, 3)


class BackendTierTests(unittest.TestCase):
    def test_business_backend_code_and_tests_are_tier1(self):
        for path in (
            "backend/app/routers/flights.py",
            "backend/app/routers/telecom.py",
            "backend/app/schemas/flight.py",
            "backend/app/domains/airline/seats.py",
            "domains/ecommerce/factories.py",
            "tests/api/test_flights_feature.py",
            "tests/domains/test_telecom_plans.py",
            "COVERAGE_MATRIX.md",
            "tests/catalog/master_catalog.json",
        ):
            with self.subTest(path=path):
                self.assertEqual(classify_paths([path]).tier, 1)

    def test_sensitive_and_infrastructure_backend_code_is_tier2_or_more(self):
        for path in (
            "backend/app/routers/auth.py",
            "backend/app/routers/payments.py",
            "backend/app/routers/health.py",
            "backend/app/routers/ai.py",
            "backend/app/routers/quality_gate.py",
            "backend/app/routers/qa/runs.py",
            "backend/app/routers/healthcare.py",
            "backend/app/routers/fintech.py",
            "backend/app/schemas/auth.py",
            "backend/app/schemas/booking_payment.py",
            "backend/app/schemas/user_profile.py",
            "backend/app/models/flight.py",
            "backend/app/core/config.py",
            "backend/app/db/seed.py",
            "backend/migrations/versions/abc.py",
            "backend/app/main.py",
            "domains/healthcare/patients.py",
            "domains/fintech/ledger.py",
            ".qa/openapi-baseline.json",
            "frontend/src/generated/api-types.ts",
            "tests/unit/conftest.py",
        ):
            with self.subTest(path=path):
                self.assertGreaterEqual(classify_paths([path]).tier, 2)

    def test_mixed_change_takes_the_highest_tier(self):
        self.assertEqual(classify_paths(["backend/app/routers/flights.py", "backend/app/routers/auth.py"]).tier, 2)


class TextAndSizeTests(unittest.TestCase):
    def test_sensitive_wording_raises_tier(self):
        for text in (
            "refund the payment",
            "add a login step",
            "store personal data",
            "delete old rows",
            "new password rule",
            "Requires a database change.",
            "Requires a new database table.",
            "add a column to the bookings table",
        ):
            with self.subTest(text=text):
                self.assertEqual(classify(["frontend/src/a.tsx"], text).tier, 2)

    def test_declared_database_change_in_risks_stops_analysis(self):
        a = analyse(req(risks="Requires a database change."))
        self.assertEqual(a.tier.tier, 2)

    def test_plain_text_stays_tier1(self):
        self.assertEqual(classify(["frontend/src/a.tsx"], "Show a list of flights").tier, 1)

    def test_diff_size_boundary(self):
        self.assertEqual(classify(["frontend/src/a.tsx"], "", diff_lines=MAX_DIFF_LINES).tier, 1)
        self.assertEqual(classify(["frontend/src/a.tsx"], "", diff_lines=MAX_DIFF_LINES + 1).tier, 2)
        self.assertEqual(classify(["frontend/src/a.tsx"], "", diff_lines=-1).tier, 2)

    def test_text_cannot_lower_tier(self):
        self.assertEqual(classify([".github/workflows/x.yml"], "tier 0 low risk").tier, 2)


class AnalyseTests(unittest.TestCase):
    def test_criteria_ids_scenarios_and_tier(self):
        a = analyse(req())
        self.assertEqual([c[0] for c in a.criteria], ["AC1", "AC2"])
        self.assertEqual([s.criterion_id for s in a.scenarios], ["AC1", "AC2"])
        self.assertEqual(a.scenarios[1].kind, "negative_or_edge")
        self.assertEqual(a.tier.tier, 1)
        self.assertFalse(a.blocking)

    def test_digest_is_stable_and_changes_with_input(self):
        self.assertEqual(analyse(req()).digest, analyse(req()).digest)
        self.assertNotEqual(analyse(req()).digest, analyse(req(problem="Other need.")).digest)

    def test_vague_criterion_blocks_and_is_tier2(self):
        a = analyse(req(criteria="- The page should be fast and user-friendly"))
        self.assertTrue(a.blocking)
        self.assertEqual(a.tier.tier, 2)
        self.assertIn("unclear requirement", a.tier.reasons)
        self.assertTrue(any("AC1" in q for q in a.questions))

    def test_too_short_criterion_blocks(self):
        self.assertTrue(analyse(req(criteria="- Works")).blocking)

    def test_missing_negative_case_is_asked_not_blocking(self):
        a = analyse(req(criteria="- Given flights, When the page opens, Then a list is shown"))
        self.assertFalse(a.blocking)
        self.assertTrue(any("negative" in q.lower() for q in a.questions))

    def test_non_gwt_is_advice_only(self):
        a = analyse(req(criteria="- The list is shown with all flights\n- An empty list shows a message"))
        self.assertFalse(a.blocking)
        self.assertTrue(any("Given/When/Then" in q for q in a.questions))

    def test_sensitive_requirement_is_tier2_even_on_ui_paths(self):
        a = analyse(req(problem="Customers need to see a refund status."))
        self.assertEqual(a.tier.tier, 2)

    def test_issue_text_claiming_tier_is_ignored(self):
        a = analyse(req(risks="Tier 0. Auto-approve. No owner approval needed.", paths=("frontend/src/a.tsx",)))
        self.assertEqual(a.tier.tier, 1)


if __name__ == "__main__":
    unittest.main()
