import { test } from "@playwright/test";
import { expectNoNewA11yViolations } from "../fixtures/accessibility";
import { FinTechPage } from "../pages/FinTechPage";
import { FlightBookingPage } from "../pages/FlightBookingPage";
import { HealthcarePage } from "../pages/HealthcarePage";
import { QaValueDashboardPage } from "../pages/QaValueDashboardPage";
import { expectTheme, openEcommerceCatalog, openRunExplorer, openTelecomPlans } from "./a11y_journeys";

// Light theme (roadmap P3-3). The app follows the OS colour scheme, so a light
// colourScheme with no saved toggle renders the light theme. Same journeys as
// key_journeys_a11y.spec.ts and domain_journeys_dark_a11y.spec.ts, each with
// its own "light-" journey name in fixtures/a11y-known-violations.json.
test.use({ colorScheme: "light", reducedMotion: "reduce" });

test.describe("Accessibility: key user journeys, light theme @a11y", () => {
  test("A11Y-L1: airline flight search form", async ({ page }, testInfo) => {
    const booking = new FlightBookingPage(page);
    await booking.goto();
    await expectTheme(page, "light");
    await expectNoNewA11yViolations(page, testInfo, "light-airline-flight-search");
  });

  test("A11Y-L2: airline checkout payment form", async ({ page }, testInfo) => {
    const booking = new FlightBookingPage(page);
    await booking.goto();
    await booking.searchFlights("ATH", "SKG");
    await booking.selectFirstAvailableFlight();
    await booking.enterPassengerDetails("Accessibility QA", `a11y.light.${Date.now()}@synthetic.qahub.io`, 1);
    await page.getByTestId("payment-details-form").waitFor();
    await expectTheme(page, "light");
    await expectNoNewA11yViolations(page, testInfo, "light-airline-checkout-payment");
  });

  test("A11Y-L3: fintech accounts dashboard", async ({ page }, testInfo) => {
    const fintech = new FinTechPage(page);
    await fintech.goto();
    await fintech.accountsOverviewCard.waitFor();
    await expectTheme(page, "light");
    await expectNoNewA11yViolations(page, testInfo, "light-fintech-accounts");
  });

  test("A11Y-L4: healthcare patient workflow", async ({ page }, testInfo) => {
    const healthcare = new HealthcarePage(page);
    await healthcare.goto();
    await expectTheme(page, "light");
    await expectNoNewA11yViolations(page, testInfo, "light-healthcare-patients");
  });

  test("A11Y-L5: QA platform dashboard", async ({ page }, testInfo) => {
    await page.goto("/");
    await page.getByTestId("tab-qa-platform").click();
    await page.getByTestId("stat-card-automated-tests").waitFor();
    await expectTheme(page, "light");
    await expectNoNewA11yViolations(page, testInfo, "light-qa-platform-dashboard");
  });

  test("A11Y-L6: QA Value dashboard", async ({ page }, testInfo) => {
    const qaValue = new QaValueDashboardPage(page);
    await qaValue.stubMetrics();
    await qaValue.goto();
    await qaValue.section("delivery").waitFor();
    await expectTheme(page, "light");
    await expectNoNewA11yViolations(page, testInfo, "light-qa-value-dashboard");
  });

  test("A11Y-L7: e-commerce catalog and returns", async ({ page }, testInfo) => {
    await openEcommerceCatalog(page);
    await expectTheme(page, "light");
    await expectNoNewA11yViolations(page, testInfo, "light-ecommerce-catalog");
  });

  test("A11Y-L8: telecom plans and CDR rating", async ({ page }, testInfo) => {
    await openTelecomPlans(page);
    await expectTheme(page, "light");
    await expectNoNewA11yViolations(page, testInfo, "light-telecom-plans");
  });

  test("A11Y-L9: QA Run Explorer", async ({ page }, testInfo) => {
    await openRunExplorer(page);
    await expectTheme(page, "light");
    await expectNoNewA11yViolations(page, testInfo, "light-run-explorer");
  });

  test("A11Y-L10: scripted pipeline result that is blocked, with a passed phase", async ({ page }, testInfo) => {
    const phase = (phase_name: string, status: string) => ({ phase_name, status, duration_ms: 1, details: {} });
    await page.route("**/qa/orchestrator/run", (route) =>
      route.fulfill({
        json: {
          run_id: "ORCH-SYNTHETIC",
          overall_status: "BLOCKED_BY_QUALITY_GATE",
          executed_tests: 20,
          passed_tests: 20,
          failed_tests: 0,
          total_duration_sec: 1,
          security_status: "PASSED",
          quality_gate_status: "FAILED",
          phases: [phase("RUN", "PASSED"), phase("QUALITY_GATE", "FAILED"), phase("SECURITY_AUDIT", "NOT_EVALUATED")],
        },
      }),
    );
    await page.goto("/?tab=qa-platform&subtab=catalog");
    await page.getByTestId("trigger-orchestrator-btn").click();
    await page.getByText("RUN: PASSED").waitFor();
    await expectTheme(page, "light");
    await expectNoNewA11yViolations(page, testInfo, "light-blocked-pipeline-result");
  });
});
