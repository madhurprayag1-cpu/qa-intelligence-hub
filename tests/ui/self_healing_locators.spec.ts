import { expect, test } from "@playwright/test";
import { recordNativeSyntheticEqual } from "./reporters/syntheticEquality";
import {
  AmbiguousMatchError,
  HealingFailedError,
  HealingNeedsReviewError,
  SelfHealingEngine,
  namesInSelector,
} from "./core/SelfHealingEngine";
import { FlightBookingPage } from "./pages/FlightBookingPage";

test.describe("Playwright Self-Healing Locator Engine (Task 6.4)", () => {
  let healer: SelfHealingEngine;

  test.beforeEach(() => {
    healer = new SelfHealingEngine(1000);
  });

  test("Scenario 1: Successfully recovers broken XPath to verified accessible ARIA locator", async ({ page }) => {
    // Render realistic component with broken legacy selector target
    await page.setContent(`
      <div class="search-form-container" style="padding: 20px;">
        <h2>Flight Search Engine</h2>
        <form id="search-form">
          <input type="text" placeholder="Origin Airport (e.g. ATH)" id="origin-field" />
          <div class="actions" style="margin-top: 10px;">
            <button
              type="button"
              data-testid="search-flights-btn"
              class="btn btn-primary"
              onclick="document.getElementById('search-result').innerText = 'FLIGHTS_DISCOVERED'"
            >
              Search Flights
            </button>
          </div>
        </form>
        <div id="search-result" style="margin-top: 10px;">AWAITING_SEARCH</div>
      </div>
    `);

    // Intentionally pass a broken hierarchical XPath that does not exist
    const brokenXPath = "//div[99]/form/div[88]/button[77]";

    // The path names no element, so the caller says which one is wanted
    const result = await healer.safeClick(page, brokenXPath, { wantedName: "Search Flights" });

    // Verify healing telemetry and invariants
    await recordNativeSyntheticEqual(result.healed, true);
    expect(result.status).toBe("VERIFIED");
    await recordNativeSyntheticEqual(result.matchCount, 1);
    await recordNativeSyntheticEqual(result.verified, true);
    expect(result.healedSelector).toMatch(/getByTestId\('search-flights-btn'\)|getByRole\('button'/);
    expect(result.confidence).toBeGreaterThanOrEqual(0.95);

    // Verify action was actually performed on the verified element
    await expect(page.locator("#search-result")).toHaveText("FLIGHTS_DISCOVERED");
  });

  test("Scenario 2: Strictly rejects ambiguous locator matches and never silently accepts incorrect element", async ({ page }) => {
    // Render multiple identical buttons without distinguishing names or testids
    await page.setContent(`
      <div class="booking-management" style="padding: 20px;">
        <h3>Reservation Actions</h3>
        <div class="row">
          <button class="action-btn" onclick="window.clicked = 'FIRST'">Cancel Reservation</button>
        </div>
        <div class="row">
          <button class="action-btn" onclick="window.clicked = 'SECOND'">Cancel Reservation</button>
        </div>
      </div>
    `);

    const brokenSelector = ".legacy-cancel-v2023";

    // 1. Invariant: throwOnAmbiguous defaults to true and throws AmbiguousMatchError
    await expect(async () => {
      await healer.safeClick(page, brokenSelector, {
        timeoutMs: 500,
        throwOnAmbiguous: true,
        wantedName: "Cancel Reservation",
      });
    }).rejects.toThrow(AmbiguousMatchError);

    // 2. When non-throwing, returns AMBIGUOUS_MATCH with verified=false and count=2
    const nonThrowingResult = await healer.safeClick(page, brokenSelector, {
      timeoutMs: 500,
      throwOnAmbiguous: false,
      wantedName: "Cancel Reservation",
    });

    await recordNativeSyntheticEqual(nonThrowingResult.healed, false);
    expect(nonThrowingResult.status).toBe("AMBIGUOUS_MATCH");
    await recordNativeSyntheticEqual(nonThrowingResult.matchCount, 2);
    await recordNativeSyntheticEqual(nonThrowingResult.verified, false);
    expect(nonThrowingResult.justification).toContain("Ambiguous match rejected");

    // Assert neither button was clicked (no state mutation occurred)
    const clickedVal = await page.evaluate(() => (window as any).clicked);
    expect(clickedVal).toBeUndefined();
  });

  test("Scenario 3: Unrecoverable selector fails explicitly with HealingFailedError", async ({ page }) => {
    // Render static informational container with no actionable elements
    await page.setContent(`
      <div class="read-only-banner" style="padding: 20px;">
        <p>Your session has expired. Please refresh your browser.</p>
      </div>
    `);

    const ghostSelector = "#non-existent-checkout-btn-999";

    // 1. Throws HealingFailedError
    await expect(async () => {
      await healer.safeClick(page, ghostSelector, { timeoutMs: 500, throwOnFailure: true });
    }).rejects.toThrow(HealingFailedError);

    // 2. When non-throwing, returns HEALING_FAILED with matchCount 0
    const failedResult = await healer.safeClick(page, ghostSelector, {
      timeoutMs: 500,
      throwOnFailure: false,
    });

    await recordNativeSyntheticEqual(failedResult.healed, false);
    expect(failedResult.status).toBe("HEALING_FAILED");
    await recordNativeSyntheticEqual(failedResult.matchCount, 0);
    await recordNativeSyntheticEqual(failedResult.verified, false);
  });

  test("Scenario 4: Valid original selector resolves immediately without healing overhead", async ({ page }) => {
    await page.setContent(`
      <div style="padding: 20px;">
        <button id="direct-action-btn" onclick="document.getElementById('status').innerText = 'CLICKED'">
          Direct Action
        </button>
        <span id="status">INITIAL</span>
      </div>
    `);

    const result = await healer.safeClick(page, "#direct-action-btn");

    await recordNativeSyntheticEqual(result.healed, false);
    expect(result.status).toBe("ORIGINAL_RESOLVED");
    await recordNativeSyntheticEqual(result.matchCount, 1);
    await recordNativeSyntheticEqual(result.verified, true);
    await expect(page.locator("#status")).toHaveText("CLICKED");
  });

  test("Scenario 5: BasePage Page Object integrates self-healing seamlessly", async ({ page }) => {
    const bookingPage = new FlightBookingPage(page);

    await page.setContent(`
      <div style="padding: 20px;">
        <button data-testid="search-flights-btn" onclick="window.searched = true">
          Search Flights
        </button>
      </div>
    `);

    // Invoke self-healing through BasePage method
    const result = await bookingPage.clickWithSelfHealing(".old-broken-search-btn-class", { wantedName: "Search Flights" });

    await recordNativeSyntheticEqual(result.healed, true);
    expect(result.status).toBe("VERIFIED");
    await recordNativeSyntheticEqual(result.matchCount, 1);

    const searched = await page.evaluate(() => (window as any).searched);
    await recordNativeSyntheticEqual(searched, true);
  });

  const CONTROLS = `
    <a href="#help" data-testid="help-link">Help</a>
    <button data-testid="cancel-booking-btn" onclick="window.clicked = 'CANCEL'">Cancel booking</button>
    <section id="pay-panel"><button data-testid="pay-now-btn" onclick="window.clicked = 'PAY'">💳 Pay now</button></section>
    <label for="mail">Pay now</label><input id="mail" placeholder="Card number" />
  `;

  for (const [what, selector, wantedName] of [
    ["a renamed test id", '[data-testid="payNow"]', undefined],
    ["a role with the visible name", "page.getByRole('link', { name: 'Pay now' })", undefined],
    ["an XPath with the text", "//div/span[text()='Pay now']", undefined],
    ["a class and the caller's name", ".btn-primary-x7f", "Pay now"],
    ["an old test id and the caller's name", '[data-testid="checkout-btn"]', "Pay now"],
  ] as const) {
    test(`Scenario 6: ${what} heals to the element with that name only`, async ({ page }) => {
      await page.setContent(CONTROLS);

      const result = await healer.safeClick(page, selector, { timeoutMs: 1500, wantedName });

      expect(result.status).toBe("VERIFIED");
      expect(result.healedSelector).toBe("page.getByTestId('pay-now-btn')");
      expect(await page.evaluate(() => (window as any).clicked)).toBe("PAY");
    });
  }

  for (const [what, selector, wantedName] of [
    ["a position only", "//div[99]/form/div[88]/button[77]", undefined],
    ["a class only", ".btn-pay-now", undefined],
    ["the name of a parent only", "#pay-now-btn > button", undefined],
    ["a name that no control carries", '[data-testid="refund-btn"]', undefined],
    ["a part of a name", '[data-testid="cancel-btn"]', undefined],
    ["two names that no single control carries", '#help-link[data-testid="pay-now-btn"].old', undefined],
    ["a wanted name without words", '[data-testid="pay-now"].old', "Button"],
    ["a name that a CSS selector excludes", '.old button:not([data-testid="cancel-booking"])', undefined],
    ["a name that an XPath excludes", "//form/button[not(@id='cancel-booking')]", undefined],
    ["a name that an XPath compares with !=", "//form/button[@id!='cancel-booking']", undefined],
    ["the value of another attribute", '.old[data-parent-id="cancel-booking"]', undefined],
    ["the start of a name", '.old[data-testid^="cancel-booking"]', undefined],
    ["the text of something inside the element", '.old:has-text("Cancel booking")', undefined],
    ["a list of selectors", "#pay-now-x, #cancel-booking", undefined],
    ["a choice between names in an XPath", "//button[@id='refund' or @id='cancel-booking']", undefined],
    ["a name that needs a position too", '.old[title="Cancel booking"]:nth-of-type(2)', undefined],
    [
      "a locator that a filter excludes",
      "page.getByRole('button').filter({ hasNot: page.getByText('Cancel booking') })",
      undefined,
    ],
  ] as const) {
    test(`Scenario 7: ${what} needs review and clicks nothing`, async ({ page }) => {
      await page.setContent(CONTROLS);

      const result = await healer.safeClick(page, selector, { timeoutMs: 200, throwOnFailure: false, wantedName });

      expect(result.status).toBe("NEEDS_REVIEW");
      expect(result.healed).toBe(false);
      expect(result.healedSelector).toBeUndefined();
      expect(result.justification).toContain("Needs review");
      await expect(healer.safeClick(page, selector, { timeoutMs: 200, wantedName })).rejects.toThrow(
        HealingNeedsReviewError
      );
      expect(await page.evaluate(() => (window as any).clicked)).toBeUndefined();
    });
  }

  test("Scenario 8: a fill heals to the field with that label, not to the button with the same name", async ({ page }) => {
    await page.setContent(CONTROLS);

    const result = await healer.safeFill(page, "#payNow", "4000", { timeoutMs: 200 });

    expect(result.status).toBe("VERIFIED");
    await expect(page.locator("#mail")).toHaveValue("4000");
    expect(await page.evaluate(() => (window as any).clicked)).toBeUndefined();
  });

  test("Scenario 9: the name comes from the last step of the selector", () => {
    expect(namesInSelector("#booking-form .row > button")).toEqual([]);
    expect(namesInSelector("//form[@id='search']/button[2]")).toEqual([]);
    expect(namesInSelector("//form[@id='search']/button[@name='go']")).toEqual(["go"]);
    expect(namesInSelector("button#go-now.primary")).toEqual(["go-now"]);
    expect(namesInSelector("page.locator('#go')")).toEqual(["go"]);
    expect(namesInSelector("page.getByRole('button')")).toEqual([]);
    expect(namesInSelector("page.getByTestId('trip').getByText('Pay now')")).toEqual(["Pay now"]);
  });

  test("Scenario 10: only an exact match on the element itself gives a name", () => {
    const names: Record<string, string[]> = {
      'button.old[type="submit"][data-testid="pay-now"]': ["pay-now"],
      "xpath=//button[@type='submit' and @id=\"pay\"][normalize-space()='Pay now']": ["pay", "Pay now"],
      'css=form:not(.old) > button[aria-label="Pay [now]"]': ["Pay [now]"],
      'button:text-is("Pay now")': ["Pay now"],
      "page.getByRole('button', { name: 'Pay now', exact: true })": ["Pay now"],
    };
    for (const [selector, expected] of Object.entries(names)) {
      expect(namesInSelector(selector), selector).toEqual(expected);
    }
    for (const selector of [
      '#pay:not(#cancel)',
      'button:is(#cancel, #pay)',
      'button:has([data-testid="cancel"])',
      '[data-testid*="cancel"]',
      '[data-testid="cancel" s]',
      '[data-testid="cancel"',
      '[title="say \\"[id="cancel"]\\""]',
      "[title=\"x' or [id='cancel']\"]:hover",
      "//button[contains(@id, 'cancel')]",
      "//button[contains(text(), 'Cancel')]",
      "//button[not(text()='Cancel')]",
      "//button[@name='cancel'][2]",
      "(//button[@name='cancel'])[2]",
      "//a[@id='pay'] | //a[@id='cancel']",
      "//button[@data-id='cancel']",
      "//button[@id='cancel']/@id",
      "text=Cancel",
      "page.getByText('Cancel').nth(1)",
      "page.getByText(/Cancel/)",
      "page.getByTestId('pay').or(page.getByTestId('cancel'))",
      "page.locator('button', { hasNot: page.locator('#cancel') })",
      "page.locator('button:not(#cancel)')",
    ]) {
      expect(namesInSelector(selector), selector).toEqual([]);
    }
  });
});

/**
 * Self-healing on the real application (gap review N1).
 *
 * The scenarios above pin the engine's contract on synthetic DOM. These run
 * the same engine against the real booking page (real frontend, backend and
 * database), so healing is exercised on a real journey and the page's real
 * DOM, with its many test ids, buttons and links.
 * SH-REAL-04 to 06: a broken selector heals to the control that carries its
 * name; without a name, or with a name no control carries, nothing is clicked.
 */
test.describe("Self-healing locators on the real booking journey (N1)", () => {
  const searchRequests = (page: import("@playwright/test").Page) => {
    const urls: string[] = [];
    page.on("request", (request) => {
      if (request.url().includes("/search/flights")) urls.push(request.url());
    });
    return urls;
  };

  async function openBookingPage(page: import("@playwright/test").Page): Promise<FlightBookingPage> {
    const bookingPage = new FlightBookingPage(page);
    await bookingPage.goto();
    await expect(page.locator('[data-testid^="flight-card-"]').first()).toBeVisible({ timeout: 10000 });
    await bookingPage.originSelect.selectOption("LHR");
    await bookingPage.destinationSelect.selectOption("JFK");
    return bookingPage;
  }

  test("SH-REAL-01: the committed test-id locator resolves without healing and runs a real search", async ({ page }) => {
    const bookingPage = await openBookingPage(page);
    const requests = searchRequests(page);

    const result = await bookingPage.clickWithSelfHealing('[data-testid="search-flights-btn"]');

    expect(result.status).toBe("ORIGINAL_RESOLVED");
    expect(result.healed).toBe(false);
    expect(result.matchCount).toBe(1);
    await expect(page.locator('[data-testid^="flight-card-"]').first()).toContainText("LHR");
    expect(requests.some((url) => url.includes("origin=LHR") && url.includes("destination=JFK"))).toBe(true);
  });

  test("SH-REAL-02: the engine's accessible-role candidate is unique on the real page and drives the search", async ({ page }) => {
    const bookingPage = await openBookingPage(page);
    const requests = searchRequests(page);

    const result = await new SelfHealingEngine(3000).safeClick(page, "page.getByRole('button', { name: 'Search Flights' })");

    expect(result.status).toBe("ORIGINAL_RESOLVED");
    expect(result.matchCount).toBe(1);
    await expect(page.locator('[data-testid^="flight-card-"]').first()).toContainText("JFK");
    expect(requests.some((url) => url.includes("origin=LHR"))).toBe(true);
    await expect(bookingPage.searchButton).toBeEnabled();
  });

  test("SH-REAL-03: candidates extracted from the real page include the real search button", async ({ page }) => {
    await openBookingPage(page);
    const engine = new SelfHealingEngine(1000);

    const candidates = await engine.extractCandidates(page, "//div[99]/form/div[88]/button[77]");
    const selectors = candidates.map((c) => c.selector);

    expect(selectors).toContain("page.getByTestId('search-flights-btn')");
    expect(selectors.some((s) => s.startsWith("page.getByRole('button', { name: '🔍 Search Flights'"))).toBe(true);
    // Ranked: every test-id candidate scores above every role candidate.
    const firstRole = candidates.findIndex((c) => c.strategy === "ACCESSIBLE_ROLE");
    const lastTestId = candidates.map((c) => c.strategy).lastIndexOf("TEST_ID");
    expect(lastTestId).toBeLessThan(firstRole);
  });

  test("SH-REAL-04: a broken search-button XPath without a name needs review and clicks nothing", async ({ page }) => {
    const bookingPage = await openBookingPage(page);
    const requests = searchRequests(page);
    const theme = await page.locator("html").getAttribute("data-theme");

    const result = await new SelfHealingEngine(1000).safeClick(page, "//div[99]/form/div[88]/button[77]", {
      throwOnFailure: false,
    });

    expect(result.status).toBe("NEEDS_REVIEW");
    expect(result.healed).toBe(false);
    expect(result.healedSelector).toBeUndefined();
    expect(requests).toHaveLength(0);
    // The first control of the page, the theme toggle, was not clicked instead.
    expect(await page.locator("html").getAttribute("data-theme")).toBe(theme);
    await expect(bookingPage.searchButton).toBeEnabled();
  });

  test("SH-REAL-05: the same XPath with the wanted name heals to the search button and runs a search", async ({ page }) => {
    await openBookingPage(page);
    const requests = searchRequests(page);

    const result = await new SelfHealingEngine(1000).safeClick(page, "//div[99]/form/div[88]/button[77]", {
      wantedName: "Search Flights",
    });

    expect(result.status).toBe("VERIFIED");
    expect(result.healedSelector).toBe("page.getByTestId('search-flights-btn')");
    await expect.poll(() => requests.some((url) => url.includes("origin=LHR"))).toBe(true);
  });

  test("SH-REAL-06: a name that no control of the page carries needs review and clicks nothing", async ({ page }) => {
    await openBookingPage(page);
    const requests = searchRequests(page);

    const healing = new SelfHealingEngine(1000).safeClick(page, '[data-testid="search-trains-btn"]');

    await expect(healing).rejects.toThrow(HealingNeedsReviewError);
    expect(requests).toHaveLength(0);
  });
});
