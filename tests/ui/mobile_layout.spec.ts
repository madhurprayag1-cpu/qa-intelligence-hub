import { expect, test, type Page } from "@playwright/test";
import { FlightBookingPage } from "./pages/FlightBookingPage";

/**
 * Phone layout (M17): the main views fit a 375px-wide screen with no sideways
 * page scroll. Wide tables and code may scroll inside their own box; the page
 * itself must not.
 */
test.use({ viewport: { width: 375, height: 812 } });

async function expectNoHorizontalPageScroll(page: Page) {
  const { scrollWidth, clientWidth } = await page.evaluate(() => ({
    scrollWidth: document.documentElement.scrollWidth,
    clientWidth: document.documentElement.clientWidth,
  }));
  expect(scrollWidth, `page is ${scrollWidth}px wide on a ${clientWidth}px screen`).toBeLessThanOrEqual(clientWidth);
}

test.describe("Phone layout at 375px", () => {
  test("MOB-01: airline flight search fits the screen", async ({ page }) => {
    const booking = new FlightBookingPage(page);
    await booking.goto();
    await expect(page.getByTestId("intro-panel")).toBeVisible();
    await expect(page.locator('[data-testid^="flight-card-"]').first()).toBeVisible();
    await expectNoHorizontalPageScroll(page);
  });

  for (const domain of ["healthcare", "fintech", "ecommerce", "telecom"] as const) {
    test(`MOB-02: ${domain} workflow fits the screen`, async ({ page }) => {
      const booking = new FlightBookingPage(page);
      await booking.goto();
      await page.getByTestId(`domain-select-${domain}`).click();
      await expect(page.getByTestId(`${domain}-view`)).toBeVisible();
      await expectNoHorizontalPageScroll(page);
    });
  }

  test("MOB-03: QA platform overview fits the screen", async ({ page }) => {
    const booking = new FlightBookingPage(page);
    await booking.goto();
    await page.getByTestId("tab-qa-platform").click();
    await expect(page.getByTestId("qa-subtab-overview")).toBeVisible();
    await expectNoHorizontalPageScroll(page);
  });

  test("MOB-04: start here panel can be dismissed", async ({ page }) => {
    const booking = new FlightBookingPage(page);
    await booking.goto();
    await page.getByTestId("intro-panel-dismiss").click();
    await expect(page.getByTestId("intro-panel")).toBeHidden();
    await page.reload();
    await expect(page.getByTestId("health-status-pill")).toBeVisible();
    await expect(page.getByTestId("intro-panel")).toBeHidden();
  });

  test("MOB-05: QA platform Run Explorer fits the screen and its controls take taps", async ({ page }) => {
    const booking = new FlightBookingPage(page);
    await booking.goto();
    await page.getByTestId("tab-qa-platform").click();
    await page.getByTestId("qa-subtab-runs").click();
    await expect(page.getByTestId("runs-list-panel")).toBeVisible();
    const airlineCard = page.getByTestId("domain-card-airline");
    await expect(airlineCard).toBeVisible();
    await expectNoHorizontalPageScroll(page);
    // A page wider than the screen let other panels sit on top of these
    // controls on a phone (nightly mobile-chrome run 49825107893).
    await airlineCard.click();
    await expect(page.getByTestId("run-explorer-container")).toContainText("Domain: airline");
    await page.locator('button[data-testid^="view-run-evidence-"]').first().click();
    await expect(page.getByRole("dialog")).toContainText("Verified Assertion Evidence");
  });

  test("MOB-06: QA platform Test Explorer fits the screen", async ({ page }) => {
    const booking = new FlightBookingPage(page);
    await booking.goto();
    await page.getByTestId("tab-qa-platform").click();
    await page.getByTestId("qa-subtab-tests").click();
    await expect(page.locator('[data-testid^="test-row-"]').first()).toBeVisible();
    await expectNoHorizontalPageScroll(page);
  });
});
