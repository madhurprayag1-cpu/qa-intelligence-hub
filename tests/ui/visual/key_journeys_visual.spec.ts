import { expect, test } from "@playwright/test";
import { FlightBookingPage } from "../pages/FlightBookingPage";
import { QaValueDashboardPage } from "../pages/QaValueDashboardPage";
import { openQaSubTab } from "../helpers/qaNav";

/**
 * Visual regression snapshots of stable UI regions on the key user journeys.
 *
 * - Component-level snapshots, not full pages: data written by other tests
 *   running in parallel (orders, accounts, patients) cannot change them.
 * - Values that change by date or run (dates, prices, health status) are masked.
 * - Baselines are Linux/Chromium images generated in CI by the
 *   "Visual baselines" workflow; see docs/GOVERNANCE.md, "UI parallelism,
 *   accessibility and visual regression", for how to update them.
 * - Tolerance is set once in playwright.config.ts (expect.toHaveScreenshot).
 */
test.use({ colorScheme: "light", viewport: { width: 1280, height: 900 } });

test.describe("Visual regression: key user journeys @visual", () => {
  test("VIS-J1: domain selector and navigation", async ({ page }) => {
    const booking = new FlightBookingPage(page);
    await booking.goto();
    await expect(page.getByTestId("domain-selector")).toHaveScreenshot("domain-selector.png");
  });

  test("VIS-J2: airline flight search form", async ({ page }) => {
    const booking = new FlightBookingPage(page);
    await booking.goto();
    const searchForm = page.locator("form", { has: booking.originSelect });
    await expect(searchForm).toHaveScreenshot("flight-search-form.png", {
      mask: [searchForm.locator('input[type="date"]')],
    });
  });

  test("VIS-J3: airline checkout payment form", async ({ page }) => {
    const booking = new FlightBookingPage(page);
    await booking.goto();
    await booking.searchFlights("ATH", "SKG");
    await booking.selectFirstAvailableFlight();
    await booking.enterPassengerDetails("Visual QA", `visual.${Date.now()}@synthetic.qahub.io`, 1);
    await booking.methodCreditCard.click();
    const paymentForm = page.getByTestId("payment-details-form");
    await expect(page.getByTestId("card-payment-fields")).toBeVisible();
    await expect(paymentForm).toHaveScreenshot("checkout-payment-form.png");
  });

  test("VIS-J4: QA platform architecture overview", async ({ page }) => {
    await page.goto("/");
    await page.getByTestId("tab-qa-platform").click();
    const overview = page.locator(".card", {
      has: page.getByRole("heading", { name: "Connected Quality Engineering Platform" }),
    });
    await expect(overview).toHaveScreenshot("qa-platform-overview.png");
  });

  test("VIS-J5: engineered defect catalog", async ({ page }) => {
    await page.goto("/");
    await page.getByTestId("tab-qa-platform").click();
    await openQaSubTab(page, "defects");
    const catalog = page.locator(".card", {
      has: page.getByRole("heading", { name: /Engineered Defect Catalog/ }),
    });
    await expect(catalog.getByTestId("defect-card-SCHEMA_CONTRACT_VIOLATION")).toBeVisible();
    await expect(catalog).toHaveScreenshot("defect-catalog.png");
  });

  test("VIS-J6: QA Value dashboard", async ({ page }) => {
    // Stubbed with the synthetic fixture, so the snapshot never follows live CI data.
    // The clock is pinned one day after the fixture's generated_at (2026-01-15), so the
    // "Snapshot is N days old" warning never appears and the image does not change daily.
    await page.clock.setFixedTime(new Date("2026-01-16T09:30:00Z"));
    const qaValue = new QaValueDashboardPage(page);
    await qaValue.stubMetrics();
    await qaValue.goto();
    await expect(qaValue.section("delivery")).toBeVisible();
    await expect(qaValue.dashboard).toHaveScreenshot("qa-value-dashboard.png");
  });
});
