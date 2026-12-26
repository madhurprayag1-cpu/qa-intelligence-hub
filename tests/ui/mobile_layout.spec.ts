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
    await expect(page.getByRole("dialog")).toContainText("Recorded checks");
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

/** The views that must fit at every width. */
const VIEWS: { name: string; url: string; ready: string }[] = [
  { name: "flights", url: "/", ready: "search-flights-btn" },
  { name: "booking tracker", url: "/?tab=manage", ready: "lookup-input" },
  { name: "healthcare", url: "/?domain=healthcare", ready: "healthcare-view" },
  { name: "fintech", url: "/?domain=fintech", ready: "fintech-view" },
  { name: "ecommerce", url: "/?domain=ecommerce", ready: "ecommerce-view" },
  { name: "telecom", url: "/?domain=telecom", ready: "telecom-view" },
  ...["overview", "tests", "runs", "defects", "ai", "gate", "runner", "self-heal", "catalog", "value"].map((subTab) => ({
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

/** Wait for the running animations inside an element to end. Endless ones (spinners) are left out. */
async function waitForAnimationsToEnd(element: Locator) {
  await element.evaluate(async (root) => {
    const ending = root
      .getAnimations({ subtree: true })
      .filter((animation) => animation.effect?.getComputedTiming().endTime !== Infinity);
    await Promise.allSettled(ending.map((animation) => animation.finished));
  });
}

for (const width of [360, 768, 1280]) {
  test.describe(`QA sub-tabs at ${width}px`, () => {
    test.use({ viewport: { width, height: 800 } });

    test(`SUBTABS-${width}: the QA sub-tabs stay in place when the latest stored run arrives`, async ({ page }) => {
      const latestRun = await holdRequests(page, "**/qa/evidence/latest*");
      await page.goto("/?tab=qa-platform");
      await expect(page.getByTestId("health-status-pill")).toContainText("Backend: HEALTHY");
      await expect(page.getByTestId("stat-total-capabilities")).toHaveText(/^\d+$/);
      await expect(page.getByTestId("stat-ai-provider")).not.toHaveText("…");
      await page.evaluate(() => document.fonts.ready);
      // The QA page slides up while it opens: measure it at rest.
      await waitForAnimationsToEnd(page.getByRole("main"));
      // Distance from the top of the page content: scrolling does not change it.
      const subTabsTop = () =>
        page.getByTestId("qa-subtab-overview").evaluate((tab) => {
          const content = tab.closest("main") as HTMLElement;
          return Math.round(tab.getBoundingClientRect().top - content.getBoundingClientRect().top);
        });
      const before = await subTabsTop();

      latestRun.release();
      await expect(page.getByTestId("stat-latest-run-stamp")).toHaveText(/^RUN-/);

      // A sub-tab that moves between press and release does not open.
      expect(await subTabsTop()).toBe(before);
    });
  });
}

/** Size and line count of each element, and into how many parts its hyphens split the text. */
async function measureText(elements: Locator) {
  return elements.evaluateAll((found) =>
    found.map((element) => {
      const text = element.textContent ?? "";
      const range = document.createRange();
      range.selectNodeContents(element);
      const lines = new Set([...range.getClientRects()].map((line) => Math.round(line.top))).size;
      const { width, height } = element.getBoundingClientRect();
      return { text, width, height, lines, parts: text.split("-").length };
    }),
  );
}

test.describe("Test Explorer table at 360px", () => {
  test.use({ viewport: { width: 360, height: 800 } });

  test("TABLE-360: the test table keeps readable columns and run links of at least 24px", async ({ page }) => {
    await page.goto("/?tab=qa-platform&subtab=tests");
    const table = page.getByTestId("test-evidence-table");
    const runLinks = table.getByRole("button", { name: /^RUN-/ });
    await expect(runLinks.first()).toBeVisible();

    const links = await measureText(runLinks);
    // WCAG 2.2, 2.5.8: a 24px target needs no free space around it.
    expect(links.filter(({ width, height }) => width < 24 || height < 24), "run links under 24px").toEqual([]);
    // An ID may break after a hyphen, never inside a part.
    const ids = [...links, ...(await measureText(table.locator("tbody code")))];
    expect(ids.length, "every row has a run ID and a capability ID").toBe(2 * links.length);
    expect(ids.filter(({ lines, parts }) => lines > parts), "IDs broken inside a part").toEqual([]);
    // The table is wider than the screen and scrolls in its own box; the page does not.
    const { scrollWidth, clientWidth } = await table.evaluate((element) => ({
      scrollWidth: element.scrollWidth,
      clientWidth: element.clientWidth,
    }));
    expect(scrollWidth, "the table scrolls instead of squeezing its columns").toBeGreaterThan(clientWidth);
    await expectNoHorizontalPageScroll(page);

    // The telecom tests have short names, so only the column's own minimum keeps their file paths readable.
    await page.getByTestId("filter-domain-select").selectOption("telecom");
    await expect(table.locator("tbody tr").first()).toContainText("TELECOM");
    const nameColumn = await table.locator("th", { hasText: "Test Name" }).boundingBox();
    expect(nameColumn?.width, "width of the test name column").toBeGreaterThan(179);
  });
});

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
