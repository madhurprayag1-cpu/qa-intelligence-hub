import { expect, test, type Page } from "@playwright/test";
import { expectNoNewA11yViolations } from "./fixtures/accessibility";
import { FlightBookingPage } from "./pages/FlightBookingPage";

/**
 * Start here panel (gap review M15): a first-time visitor learns what the site
 * is and who built it, gets a short tour of the main areas and a link to the
 * source code. Dismiss is remembered; the header's "Start here" button brings
 * the panel back.
 *
 * Each test runs in a fresh browser context, so every test is a first visit.
 * Read-only journey: it saves nothing on the backend, so it runs in parallel
 * with any test and on the read-only public demo.
 */
const REPO_URL = "https://github.com/madhurprayag1-cpu/qa-intelligence-hub";

function startPanel(page: Page) {
  return page.getByRole("region", { name: "Start here" });
}

async function openHome(page: Page) {
  const booking = new FlightBookingPage(page);
  await booking.goto();
  await expect(startPanel(page)).toBeVisible();
}

test.describe("Start here panel", () => {
  test("START-01: a first visit explains what the site is and who built it", async ({ page }) => {
    await openHome(page);
    const panel = startPanel(page);

    await expect(panel.getByRole("heading", { name: "Start here" })).toBeVisible();
    await expect(page.getByTestId("intro-panel-about")).toContainText("QA Intelligence Hub is a QA portfolio");
    await expect(page.getByTestId("intro-panel-about")).toContainText("five demo domains");
    await expect(page.getByTestId("intro-panel-author")).toHaveText("Built by Madhur Prayag.");

    const tour = panel.getByRole("list", { name: "Quick tour" });
    await expect(tour.getByRole("listitem")).toHaveCount(5);
    for (const action of [
      "Open flight search",
      "Open booking tracker",
      "Open Healthcare demo",
      "Open QA overview",
      "Open Test Explorer",
    ]) {
      await expect(tour.getByRole("button", { name: action })).toBeVisible();
    }
    // The landing page is the first tour stop.
    await expect(tour.getByRole("button", { name: "Open flight search" })).toHaveAttribute("aria-current", "step");
  });

  test("START-02: the GitHub link points to the repository and opens in a new tab", async ({ page }) => {
    await openHome(page);

    const link = startPanel(page).getByRole("link", { name: /GitHub repository/ });
    await expect(link).toHaveAttribute("href", REPO_URL);
    await expect(link).toHaveAttribute("target", "_blank");
    await expect(link).toHaveAttribute("rel", /noopener/);
  });

  test("START-03: the tour buttons open each main area", async ({ page }) => {
    await openHome(page);
    const panel = startPanel(page);

    await panel.getByRole("button", { name: "Open booking tracker" }).click();
    await expect(page.getByTestId("tab-manage")).toHaveAttribute("aria-selected", "true");
    await expect(page.getByTestId("lookup-input")).toBeVisible();

    await panel.getByRole("button", { name: "Open Healthcare demo" }).click();
    await expect(page.getByTestId("domain-select-healthcare")).toHaveAttribute("aria-selected", "true");
    await expect(page.getByTestId("healthcare-view")).toBeVisible();

    await panel.getByRole("button", { name: "Open QA overview" }).click();
    await expect(page.getByTestId("tab-qa-platform")).toHaveAttribute("aria-selected", "true");
    await expect(page.getByTestId("qa-subtab-overview")).toHaveClass(/active/);

    await panel.getByRole("button", { name: "Open Test Explorer" }).click();
    await expect(page.getByTestId("qa-subtab-tests")).toHaveClass(/active/);
    await expect(page).toHaveURL(/[?&]subtab=tests/);

    await panel.getByRole("button", { name: "Open flight search" }).click();
    await expect(page.getByTestId("domain-select-airline")).toHaveAttribute("aria-selected", "true");
    await expect(page.getByTestId("tab-flights")).toHaveAttribute("aria-selected", "true");
    await expect(page.getByTestId("search-flights-btn")).toBeVisible();
  });

  test("START-04: dismiss is remembered and the header button reopens the panel", async ({ page }) => {
    await openHome(page);
    const reopen = page.getByTestId("start-here-open");

    await startPanel(page).getByRole("button", { name: "Dismiss the start here panel" }).click();
    await expect(startPanel(page)).toBeHidden();
    // Focus is not lost with the panel: it lands on the header button.
    await expect(reopen).toBeFocused();

    await page.reload();
    await expect(page.getByTestId("health-status-pill")).toBeVisible();
    await expect(startPanel(page)).toBeHidden();

    await reopen.click();
    await expect(startPanel(page)).toBeVisible();
    await expect(startPanel(page).getByRole("heading", { name: "Start here" })).toBeFocused();

    // Reopening clears the remembered dismiss, so it shows again after a reload.
    await page.reload();
    await expect(startPanel(page)).toBeVisible();
  });

  test("START-05: the panel is reachable and usable with the keyboard only", async ({ page }) => {
    await openHome(page);
    const dismiss = page.getByTestId("intro-panel-dismiss");

    await dismiss.focus();
    await page.keyboard.press("Tab");
    await expect(page.getByTestId("intro-tour-go-flights")).toBeFocused();
    await page.keyboard.press("Tab");
    await expect(page.getByTestId("intro-tour-go-manage")).toBeFocused();
    await page.keyboard.press("Enter");
    await expect(page.getByTestId("tab-manage")).toHaveAttribute("aria-selected", "true");

    await dismiss.focus();
    await page.keyboard.press("Enter");
    await expect(startPanel(page)).toBeHidden();
    await expect(page.getByTestId("start-here-open")).toBeFocused();
    await page.keyboard.press("Enter");
    await expect(startPanel(page)).toBeVisible();
  });
});

for (const colorScheme of ["light", "dark"] as const) {
  test.describe(`Start here panel accessibility, ${colorScheme} theme @a11y`, () => {
    test.use({ colorScheme, reducedMotion: "reduce" });

    test(`START-A11Y-${colorScheme}: the panel has no axe violations`, async ({ page }, testInfo) => {
      await openHome(page);
      await expect(page.locator("html")).toHaveAttribute("data-theme", colorScheme);
      await expectNoNewA11yViolations(page, testInfo, `${colorScheme}-start-here-panel`, {
        include: '[data-testid="intro-panel"]',
      });
    });
  });
}
