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
});
