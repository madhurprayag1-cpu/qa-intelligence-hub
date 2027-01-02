import { resolve } from "node:path";
import { expect, test, type Page, type TestInfo } from "@playwright/test";
import { waitForSettledStyles } from "./fixtures/accessibility";
import { FlightBookingPage } from "./pages/FlightBookingPage";
import { openQaSubTab } from "./helpers/qaNav";

/**
 * Documentation screenshots (gap review M15, decision D9).
 *
 * These tests capture real screenshots of the running app for
 * docs/DEMO_WALKTHROUGH.md and the README. They assert only that each view is
 * on screen; they are not visual regression checks (those live in
 * tests/ui/visual with committed baselines).
 *
 * The PNG files go to test-results/docs-screenshots/, which the CI e2e job
 * uploads with the rest of test-results/ as the "ci-evidence-e2e" artifact.
 * A maintainer copies the ones worth keeping into docs/screenshots/. The file
 * name ends with the Playwright project, so the nightly cross-browser run does
 * not overwrite the Chromium captures.
 *
 * Read-only journey: it saves nothing on the backend.
 */
const OUTPUT_DIR = resolve(__dirname, "../../test-results/docs-screenshots");

test.use({ viewport: { width: 1280, height: 900 }, reducedMotion: "reduce" });

function screenshotPath(testInfo: TestInfo, name: string): string {
  return resolve(OUTPUT_DIR, `${name}-${testInfo.project.name}.png`);
}

async function openHome(page: Page): Promise<void> {
  const booking = new FlightBookingPage(page);
  await booking.goto();
  await expect(page.getByTestId("intro-panel")).toBeVisible();
  await waitForSettledStyles(page);
}

for (const colorScheme of ["light", "dark"] as const) {
  test.describe(`Documentation screenshots, ${colorScheme} theme`, () => {
    test.use({ colorScheme });

    test(`DOC-SHOT-01-${colorScheme}: start here panel`, async ({ page }, testInfo) => {
      await openHome(page);
      await expect(page.locator("html")).toHaveAttribute("data-theme", colorScheme);
      const file = screenshotPath(testInfo, `start-here-panel-${colorScheme}`);
      await page.getByTestId("intro-panel").screenshot({ path: file, animations: "disabled" });
      await testInfo.attach(`start-here-panel-${colorScheme}`, { path: file, contentType: "image/png" });
    });
  });
}

test.describe("Documentation screenshots, light theme pages", () => {
  test.use({ colorScheme: "light" });

  test("DOC-SHOT-02: home page on first visit", async ({ page }, testInfo) => {
    await openHome(page);
    const file = screenshotPath(testInfo, "home-first-visit");
    await page.screenshot({ path: file, animations: "disabled" });
    await testInfo.attach("home-first-visit", { path: file, contentType: "image/png" });
  });

  test("DOC-SHOT-03: QA platform Test Explorer", async ({ page }, testInfo) => {
    await openHome(page);
    await page.getByTestId("intro-panel-dismiss").click();
    await page.getByTestId("tab-qa-platform").click();
    await openQaSubTab(page, "tests");
    await expect(page.getByTestId("test-explorer-container")).toBeVisible({ timeout: 15000 });
    await expect(page.locator('[data-testid="test-evidence-table"] tbody tr').first()).toBeVisible({ timeout: 15000 });
    await waitForSettledStyles(page);
    const file = screenshotPath(testInfo, "qa-test-explorer");
    await page.screenshot({ path: file, animations: "disabled" });
    await testInfo.attach("qa-test-explorer", { path: file, contentType: "image/png" });
  });
});
