import { test } from "@playwright/test";
import { expectNoNewA11yViolations } from "../fixtures/accessibility";
import { FinTechPage } from "../pages/FinTechPage";
import { FlightBookingPage } from "../pages/FlightBookingPage";
import { HealthcarePage } from "../pages/HealthcarePage";
import { QaValueDashboardPage } from "../pages/QaValueDashboardPage";

// The theme now follows the OS colour scheme. Keep these journeys on the dark
// theme they have always scanned; light-theme journeys are a separate follow-up
// (some domain views still use hard-coded colours tuned for dark).
test.use({ colorScheme: "dark", reducedMotion: "reduce" });

/**
 * Accessibility (axe-core, WCAG 2.1 A/AA) on the five key user journeys.
 * Each journey is scanned at the state a real user reaches, not only on load.
 * Known open defects are listed in fixtures/a11y-known-violations.json.
 */
test.describe("Accessibility: key user journeys @a11y", () => {
  test("A11Y-J1: airline flight search form", async ({ page }, testInfo) => {
    const booking = new FlightBookingPage(page);
    await booking.goto();
    await expectNoNewA11yViolations(page, testInfo, "airline-flight-search");
  });

  test("A11Y-J2: airline checkout payment form", async ({ page }, testInfo) => {
    const booking = new FlightBookingPage(page);
    await booking.goto();
    await booking.searchFlights("ATH", "SKG");
    await booking.selectFirstAvailableFlight();
    await booking.enterPassengerDetails("Accessibility QA", `a11y.${Date.now()}@synthetic.qahub.io`, 1);
    await page.getByTestId("payment-details-form").waitFor();
    await expectNoNewA11yViolations(page, testInfo, "airline-checkout-payment");
  });

  test("A11Y-J3: fintech accounts dashboard", async ({ page }, testInfo) => {
    const fintech = new FinTechPage(page);
    await fintech.goto();
    await fintech.accountsOverviewCard.waitFor();
    await expectNoNewA11yViolations(page, testInfo, "fintech-accounts");
  });

  test("A11Y-J4: healthcare patient workflow", async ({ page }, testInfo) => {
    const healthcare = new HealthcarePage(page);
    await healthcare.goto();
    await expectNoNewA11yViolations(page, testInfo, "healthcare-patients");
  });

  test("A11Y-J5: QA platform dashboard", async ({ page }, testInfo) => {
    await page.goto("/");
    await page.getByTestId("tab-qa-platform").click();
    await page.getByTestId("stat-card-automated-tests").waitFor();
    await expectNoNewA11yViolations(page, testInfo, "qa-platform-dashboard");
  });

  test("A11Y-J6: QA Value dashboard", async ({ page }, testInfo) => {
    const qaValue = new QaValueDashboardPage(page);
    await qaValue.stubMetrics();
    await qaValue.goto();
    await qaValue.section("delivery").waitFor();
    await expectNoNewA11yViolations(page, testInfo, "qa-value-dashboard");
  });
});
