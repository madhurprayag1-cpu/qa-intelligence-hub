import { expect, test, type Locator, type Page } from "@playwright/test";
import { expectNoNewA11yViolations } from "./fixtures/accessibility";
import { FlightBookingPage } from "./pages/FlightBookingPage";

/**
 * Start here panel (gap review M15): a first-time visitor learns what the site
 * is and who built it, gets a short tour of the main areas and a link to the
 * source code. Dismiss is remembered; the footer's About page ("Take the quick tour") brings
 * the panel back.
 *
 * Each test runs in a fresh browser context, so every test is a first visit.
 * Read-only journey: it saves nothing on the backend, so it runs in parallel
 * with any test and on the read-only public demo.
 */
const REPO_URL = "https://github.com/madhurprayag1-cpu/qa-intelligence-hub";

function startPanel(page: Page) {
  return page.getByRole("region", { name: "Welcome" });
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

    await expect(panel.getByRole("heading", { name: "Welcome" })).toBeVisible();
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

  for (const viewport of [
    { width: 1280, height: 800 },
    { width: 360, height: 740 },
  ]) {
    test(`START-06: each tour step brings its panel into view and focuses the heading (${viewport.width}px)`, async ({
      page,
    }) => {
      await page.setViewportSize(viewport);
      // The public demo runs read-only: the tour must work there too.
      await page.route("**/health", async (route) => {
        const response = await route.fetch();
        await route.fulfill({ response, json: { ...(await response.json()), public_demo_read_only: true } });
      });
      await openHome(page);
      await expect(page.getByTestId("readonly-demo-banner")).toBeVisible();
      const panel = startPanel(page);
      await expect(panel).not.toContainText("book and pay");

      for (const action of [
        "Open flight search",
        "Open booking tracker",
        "Open Healthcare demo",
        "Open QA overview",
        "Open Test Explorer",
      ]) {
        await panel.getByRole("button", { name: action }).click();
        const heading = page.locator("#main-tabpanel").locator("h2:focus, h3:focus");
        await expect(heading, action).toHaveCount(1);
        await expect(heading, action).toBeInViewport({ ratio: 1 });
        // Nothing (such as the sticky header) covers it.
        const covered = await heading.evaluate((element) => {
          const box = element.getBoundingClientRect();
          const top = document.elementFromPoint(box.x + 5, box.y + box.height / 2);
          return top !== element && !element.contains(top);
        });
        expect(covered, `${action}: heading covered`).toBe(false);
      }
    });
  }

  test("START-07: the skip link moves past the header", async ({ page }) => {
    await openHome(page);
    const skip = page.getByRole("link", { name: "Skip to main content" });
    await expect(skip).not.toBeInViewport();

    await skip.focus();
    await expect(skip).toBeInViewport({ ratio: 1 });
    await page.keyboard.press("Enter");

    await expect(page.getByRole("main")).toBeFocused();
    await page.keyboard.press("Tab");
    await expect(page.getByTestId("intro-panel-dismiss")).toBeFocused();
  });

  test("START-04: dismiss is remembered and the footer button reopens the panel", async ({ page }, testInfo) => {
    await openHome(page);
    const reopen = page.getByTestId("about-open");

    const dismiss = startPanel(page).getByRole("button", { name: "Dismiss the welcome panel" });
    // Start from a specified top-of-page viewport; a mobile click can otherwise
    // scroll an off-screen action into view before the handler runs.
    await page.evaluate(() => window.scrollTo({ top: 0, behavior: "instant" }));
    await expect.poll(() => page.evaluate(() => window.scrollY)).toBe(0);
    await expect(page.getByRole("banner")).toBeInViewport();
    await expect(dismiss).toBeInViewport({ ratio: 1 });
    await (testInfo.project.name === "mobile-chrome" ? clickVisibleDismissCenter(page, dismiss) : dismiss.click());
    await expect(startPanel(page)).toBeHidden();
    // Focus is not lost with the panel: it lands on the page content, still at the top.
    await expect(page.getByRole("main")).toBeFocused();
    await expect(page.getByRole("banner")).toBeInViewport();

    await reloadHomeForFooterClick(page, reopen);
    await expect(page.getByTestId("health-status-pill")).toBeVisible();
    await expect(startPanel(page)).toBeHidden();

    await reopen.click();
    await expect(page.getByTestId("about-page")).toBeVisible();
    await page.getByTestId("about-tour").click();
    await expect(startPanel(page)).toBeVisible();
    await expect(startPanel(page).getByRole("heading", { name: "Welcome" })).toBeFocused();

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
    // The tour moves the focus to the opened view's heading as soon as the view's code has loaded.
    await expect(page.locator("#main-tabpanel").locator("h2:focus, h3:focus")).toHaveCount(1);

    await dismiss.focus();
    await page.keyboard.press("Enter");
    await expect(startPanel(page)).toBeHidden();
    await expect(page.getByRole("main")).toBeFocused();
    await page.getByTestId("about-open").focus();
    await page.keyboard.press("Enter");
    await expect(page.getByTestId("about-page")).toBeVisible();
    await page.getByTestId("about-tour").focus();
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

async function clickVisibleDismissCenter(page: Page, dismiss: Locator) {
  // Native diagnostic run 52598800660: locator.click() moved the fully
  // visible button to y=-0.5 (scrollY=356) before the first pointerdown.
  // Click the verified visible center using real pointer input instead,
  // without Playwright's automatic scroll-to-action preparation.
  await expect(dismiss).toBeVisible();
  await expect(dismiss).toBeEnabled();
  const target: { point: { x: number; y: number } | null } = { point: null };
  await expect.poll(async () => {
    target.point = await dismiss.evaluate(async (button) => {
      const sample = () => {
        const { left, top, right, bottom, width, height } = button.getBoundingClientRect();
        const viewport = window.visualViewport;
        const viewLeft = viewport?.offsetLeft ?? 0;
        const viewTop = viewport?.offsetTop ?? 0;
        const viewRight = viewLeft + (viewport?.width ?? window.innerWidth);
        const viewBottom = viewTop + (viewport?.height ?? window.innerHeight);
        const x = left + width / 2;
        const y = top + height / 2;
        const hit = document.elementFromPoint(x, y);
        if (!button.isConnected || width <= 0 || height <= 0 || window.scrollY !== 0 ||
            left < viewLeft || top < viewTop || right > viewRight || bottom > viewBottom ||
            !hit || !button.contains(hit)) return null;
        return { x, y, width, height };
      };
      const first = sample();
      await new Promise<void>((resolve) => requestAnimationFrame(() => resolve()));
      const second = sample();
      await new Promise<void>((resolve) => requestAnimationFrame(() => resolve()));
      const third = sample();
      if (!first || !second || !third) return null;
      type Geometry = { x: number; y: number; width: number; height: number };
      const same = (a: Geometry, b: Geometry) =>
        a.x === b.x && a.y === b.y && a.width === b.width && a.height === b.height;
      if (!same(first, second) || !same(second, third)) return null;
      return { x: third.x, y: third.y };
    });
    return target.point !== null;
  }, { message: "Dismiss button stays fully visible and hit-testable at scrollY=0 for three frames" }).toBe(true);
  if (!target.point) throw new Error("No stable visible dismiss-button center");
  await page.mouse.click(target.point.x, target.point.y);
}

/** Wait for the initial home content that can move the footer during reload. */
async function reloadHomeForFooterClick(page: Page, reopen: Locator) {
  // Observe the new request rather than a pending response from the old page.
  const [flightRequest] = await Promise.all([
    page.waitForRequest((request) => {
      const url = new URL(request.url());
      return request.method() === "GET" && url.pathname.endsWith("/search/flights") &&
        url.searchParams.get("origin") === "ATH" && url.searchParams.get("destination") === "SKG";
    }),
    page.reload(),
  ]);
  const flightResponse = await flightRequest.response();
  if (!flightResponse) throw new Error("Initial flight search did not receive a response");
  expect(flightResponse.ok()).toBe(true);
  const flights: unknown = await flightResponse.json();
  if (!Array.isArray(flights)) throw new Error("Initial flight search did not return a flight array");

  await expect(page.getByTestId("health-status-pill")).toContainText(/Backend: HEALTHY/i);
  await expect(page.getByTestId("ai-provider-pill")).toHaveText(/^AI: (?:UNAVAILABLE|.+ \((?:LIVE|HERMETIC)\))$/);
  await expect(page.getByTestId("origin-select").locator('option[value="ATH"]')).toBeAttached();
  await expect(page.getByTestId("destination-select").locator('option[value="SKG"]')).toBeAttached();
  await expect(page.locator('[data-testid^="flight-card-"]')).toHaveCount(flights.length);
  await page.evaluate(() => document.fonts.ready.then(() => undefined));
  await reopen.scrollIntoViewIfNeeded();
  await expect(reopen).toBeInViewport({ ratio: 1 });
}
