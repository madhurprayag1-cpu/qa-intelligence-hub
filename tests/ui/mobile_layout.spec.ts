import { expect, test, type Locator, type Page } from "@playwright/test";
import { holdRequests } from "./fixtures/networkFaults";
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

  test("MOB-05: QA platform Run Explorer fits the screen and its controls take taps", async ({ page, hasTouch }) => {
    // Phone projects (Pixel 7, iPhone 14) have a touchscreen: send real touch
    // input with tap(), because click() goes through page.mouse. tap() needs
    // hasTouch, so desktop projects (no touchscreen) keep click().
    const press = (target: Locator) => (hasTouch ? target.tap() : target.click());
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
    await press(airlineCard);
    await expect(page.getByTestId("run-explorer-container")).toContainText("Domain: airline");
    await press(page.locator('button[data-testid^="view-run-evidence-"]').first());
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

/**
 * The views that fit at every width. Run Explorer, the test runner and the
 * catalog have their own page-width checks beside their components.
 */
const VIEWS: { name: string; url: string; ready: string }[] = [
  { name: "flights", url: "/", ready: "search-flights-btn" },
  { name: "booking tracker", url: "/?tab=manage", ready: "lookup-input" },
  { name: "healthcare", url: "/?domain=healthcare", ready: "healthcare-view" },
  { name: "fintech", url: "/?domain=fintech", ready: "fintech-view" },
  { name: "ecommerce", url: "/?domain=ecommerce", ready: "ecommerce-view" },
  { name: "telecom", url: "/?domain=telecom", ready: "telecom-view" },
  ...["overview", "tests", "defects", "ai", "gate", "self-heal", "value"].map((subTab) => ({
    name: `QA ${subTab}`,
    url: `/?tab=qa-platform&subtab=${subTab}`,
    ready: `qa-subtab-${subTab}`,
  })),
];

for (const width of [360, 768, 1280]) {
  test.describe(`Page width at ${width}px`, () => {
    test.use({ viewport: { width, height: 800 } });

    for (const view of VIEWS) {
      test(`WIDTH-${width}: ${view.name} has no sideways page scroll`, async ({ page }) => {
        await page.goto(view.url);
        await expect(page.getByTestId("health-status-pill")).toContainText("Backend: HEALTHY");
        await expect(page.getByTestId(view.ready)).toBeVisible();
        await expectNoHorizontalPageScroll(page);
      });
    }
  });
}

for (const width of [360, 412, 768, 1280]) {
  test.describe(`Header size at ${width}px`, () => {
    test.use({ viewport: { width, height: 823 } });

    test(`HEADER-${width}: the header keeps its height when the backend and AI status arrive`, async ({ page }) => {
      const health = await holdRequests(page, "**/health");
      const aiStatus = await holdRequests(page, "**/qa/ai/providers/status");
      await page.goto("/");
      const header = page.getByRole("banner");
      await expect(header).toContainText("Connecting...");
      // Text width depends on the web font: measure both states with it loaded.
      await page.evaluate(() => document.fonts.ready);
      const before = await header.boundingBox();

      health.release();
      aiStatus.release();
      await expect(header).toContainText("Backend: HEALTHY");
      await expect(page.getByTestId("ai-provider-pill")).toContainText(/HERMETIC|LIVE/);

      expect((await header.boundingBox())?.height).toBe(before?.height);
    });
  });
}

test("FIXED-01: a fixed box inside an opened panel is placed on the screen, not on the panel", async ({ page }) => {
  await page.goto("/?tab=manage");
  const card = page.locator(".card.fade-in").first();
  await expect(card).toBeVisible();
  await expect
    .poll(() =>
      card.evaluate((element) => {
        const probe = document.createElement("div");
        probe.style.cssText = "position: fixed; top: 0; left: 0; width: 1px; height: 1px";
        element.append(probe);
        const { x, y } = probe.getBoundingClientRect();
        probe.remove();
        return { x, y };
      }),
    )
    .toEqual({ x: 0, y: 0 });
});
