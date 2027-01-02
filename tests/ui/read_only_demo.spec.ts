import { expect, test, type Page } from "@playwright/test";

/**
 * The read-only public demo as a visitor sees it.
 *
 * The backend of the E2E run is writable, so this spec puts the page in
 * public-demo mode with the two answers that differ there:
 *   - GET /health reports `public_demo_read_only: true` (the rest of the body is real);
 *   - records the public demo hides answer 404, as backend/app/core/production_safety.py does.
 * Everything else (flights, products, plans, dosage) is the real backend.
 */
const HIDDEN_RECORDS =
  /\/(?:bookings\/(?!ancillaries\/catalog)|payments\/|healthcare\/(?:patients|observations|appointments)|fintech\/(?:accounts|transactions)|ecommerce\/orders|telecom\/subscribers)/;

/**
 * Switches the page to public-demo mode; returns the hidden-record requests the page made.
 * While `outage.active` is true, GET /health answers 503.
 */
async function openAsPublicDemo(page: Page, outage = { active: false }): Promise<string[]> {
  const hiddenRequests: string[] = [];
  await page.route(/\/health$/, async (route) => {
    if (outage.active) {
      return route.fulfill({ status: 503, headers: { "access-control-allow-origin": "*" }, json: { detail: "down" } });
    }
    const response = await route.fetch();
    const body = (await response.json()) as Record<string, unknown>;
    await route.fulfill({ response, json: { ...body, public_demo_read_only: true } });
  });
  await page.route(HIDDEN_RECORDS, async (route) => {
    // The page itself and its scripts are not API calls.
    if (!["fetch", "xhr"].includes(route.request().resourceType())) return route.fallback();
    hiddenRequests.push(`${route.request().method()} ${new URL(route.request().url()).pathname}`);
    await route.fulfill({
      status: 404,
      headers: { "access-control-allow-origin": "*" },
      contentType: "application/json",
      body: JSON.stringify({ detail: "Not found" }),
    });
  });
  return hiddenRequests;
}

/** One first view: where it is, and what proves it finished loading. */
const FIRST_VIEWS = [
  { name: "Flight search", url: "/?domain=airline&tab=flights", loaded: '[data-testid="origin-select"] option' },
  // The tracker finds the demo bookings made in this browser tab, so it hides nothing.
  { name: "Booking tracker", url: "/?domain=airline&tab=manage", loaded: '[data-testid="tracker-demo-note"]' },
  // Healthcare saves and lists records in the browser tab, so it hides nothing.
  { name: "Healthcare", url: "/?domain=healthcare&tab=flights", loaded: '[data-testid="select-practitioner"] option' },
  // FinTech opens and lists accounts in the browser tab, so it hides nothing.
  { name: "FinTech", url: "/?domain=fintech&tab=flights", loaded: '[data-testid="submit-new-account-btn"]' },
  // E-Commerce checks out and lists orders in the browser tab, so it hides nothing.
  { name: "E-Commerce", url: "/?domain=ecommerce&tab=flights", loaded: '[data-testid^="product-card-"]' },
  { name: "Telecom", url: "/?domain=telecom&tab=flights", loaded: '[data-testid^="plan-card-"]' },
] as const;

test.describe("Read-only public demo", () => {
  for (const view of FIRST_VIEWS) {
    test(`RO-01 ${view.name}: the first view shows no error and asks for no hidden record`, async ({ page }) => {
      const hiddenRequests = await openAsPublicDemo(page);
      await page.goto(view.url);

      await expect(page.getByTestId("readonly-demo-banner")).toBeVisible({ timeout: 15000 });
      await expect(page.locator(view.loaded).first()).toBeAttached({ timeout: 10000 });
      await expect(page.locator('[aria-busy="true"]')).toHaveCount(0);
      await expect(page.getByRole("alert")).toHaveCount(0);
      await expect(page.getByRole("button", { name: "Retry" })).toHaveCount(0);
      expect(hiddenRequests).toEqual([]);
    });
  }

  test("RO-02: the booking lookup works on demo bookings of this tab and asks the server for nothing", async ({ page }) => {
    const hiddenRequests = await openAsPublicDemo(page);
    await page.goto("/?domain=airline&tab=manage");

    await expect(page.getByTestId("tracker-demo-note")).toContainText("demo bookings you made in this browser tab");
    await expect(page.getByTestId("lookup-input")).toBeEnabled();
    await page.getByTestId("lookup-input").fill("QAH-00000000");
    await page.getByTestId("lookup-btn").click();
    await expect(page.getByRole("alert")).toContainText("No demo booking with that reference");
    expect(hiddenRequests).toEqual([]);
  });

  for (const [domain, count] of [["healthcare", 3], ["fintech", 2], ["ecommerce", 3], ["telecom", 4]] as const) {
    test(`RO-03 ${domain}: defect switches are off and say why`, async ({ page }) => {
      await openAsPublicDemo(page);
      await page.goto(`/?domain=${domain}&tab=flights`);

      const switches = page.locator('select[id$="-defect"]');
      await expect(page.locator('[id$="-defect-off"]')).toHaveCount(count);
      await expect(switches).toHaveCount(count);
      for (const defectSwitch of await switches.all()) {
        await expect(defectSwitch).toBeDisabled();
        await expect(defectSwitch).toHaveAccessibleDescription(/server ignores defect switches/);
      }
    });
  }

  test("RO-04: the dosage calculator still works, without a defect", async ({ page }) => {
    await openAsPublicDemo(page);
    await page.goto("/?domain=healthcare&tab=flights");

    await expect(page.getByTestId("domain-demo-note")).toBeVisible();
    await page.getByTestId("submit-dosage-btn").click();
    await expect(page.getByTestId("dosage-single-dose")).toHaveText("314 mg");
    await expect(page.getByRole("alert")).toHaveCount(0);
  });

  // The buttons a visitor can use in each view, so the test cannot pass by pressing nothing.
  const USABLE_BUTTONS: Record<string, string[]> = {
    "Booking tracker": ["clear-demo-bookings-btn"],
    Healthcare: ["submit-patient-btn", "submit-observation-btn", "submit-appointment-btn", "healthcare-reset-btn", "submit-dosage-btn"],
    FinTech: ["submit-kyc-btn", "submit-new-account-btn", "submit-fraud-btn"],
    "E-Commerce": ["ecommerce-refresh-btn", "validate-cart-btn"],
    Telecom: ["telecom-refresh-btn"],
  };
  for (const view of FIRST_VIEWS.filter((item) => item.name in USABLE_BUTTONS)) {
    test(`RO-05 ${view.name}: no usable button shows an error or asks for a hidden record`, async ({ page }) => {
      const hiddenRequests = await openAsPublicDemo(page);
      await page.goto(view.url);
      await expect(page.locator(view.loaded).first()).toBeAttached({ timeout: 10000 });
      await expect(page.locator('[aria-busy="true"]')).toHaveCount(0);

      // Every button of the view itself, by test id: the list grows while the cart fills.
      const buttons = page.locator("main").locator("button:enabled[data-testid], [role='button'][data-testid]");
      const pressed: string[] = [];
      for (;;) {
        const ids = await buttons.evaluateAll((found) => found.map((button) => button.getAttribute("data-testid") ?? ""));
        // Checkout empties the cart, so its button stays off afterwards; RO-09 covers it.
        const usable = ids.filter((id) => !pressed.includes(id) && !/^(?:tab-|domain-select-|submit-checkout-btn$)/.test(id));
        // Buttons that empty the cart come last, so the cart check is pressed while the cart has items.
        const next = usable.find((id) => !/^(?:qty-minus|remove-item)-/.test(id)) ?? usable[0];
        if (!next) break;
        pressed.push(next);
        await page.getByTestId(next).click();
        // A running action disables its own button (and others); wait until it has answered.
        await expect(page.locator(`[data-testid="${next}"]:disabled`)).toHaveCount(0);
        await expect(page.locator('[aria-busy="true"]')).toHaveCount(0);
        await expect(page.getByRole("alert"), `after ${next}`).toHaveCount(0);
        expect(hiddenRequests, `after ${next}`).toEqual([]);
      }
      expect(pressed).toEqual(expect.arrayContaining(USABLE_BUTTONS[view.name] ?? []));
    });
  }

  test("RO-08 FinTech: two demo accounts and a transfer between them work in the tab and save nothing on the server", async ({ page }) => {
    const hiddenRequests = await openAsPublicDemo(page);
    await page.goto("/?domain=fintech&tab=flights");

    const open = page.getByTestId("submit-new-account-btn");
    await expect(open).toBeEnabled({ timeout: 10000 });
    await open.click();
    await expect(page.getByTestId("fintech-success-banner")).toContainText("created with initial balance");
    await open.click();
    await expect(page.getByTestId("select-transfer-dest").locator("option")).toHaveCount(2);
    await page.getByTestId("submit-transfer-btn").click();
    await expect(page.getByTestId("fintech-success-banner")).toContainText("SETTLED");
    await expect(page.getByRole("alert")).toHaveCount(0);
    expect(hiddenRequests).toEqual([]);
  });

  test("RO-09 E-Commerce: checkout works in the tab, the order is listed and the server saves nothing", async ({ page }) => {
    const hiddenRequests = await openAsPublicDemo(page);
    await page.goto("/?domain=ecommerce&tab=flights");

    const checkout = page.getByTestId("submit-checkout-btn");
    await expect(checkout).toBeEnabled({ timeout: 10000 });
    await checkout.click();
    await expect(page.getByTestId("ecommerce-success-banner")).toContainText("AUTHORIZED");
    await expect(page.getByTestId("select-order-id").locator("option")).not.toHaveCount(0);
    await expect(page.getByRole("alert")).toHaveCount(0);
    expect(hiddenRequests).toEqual([]);
  });

  test("RO-07: every product category of the filter is one the server accepts", async ({ page }) => {
    await openAsPublicDemo(page);
    await page.goto("/?domain=ecommerce&tab=flights");
    await expect(page.locator('[data-testid^="product-card-"]').first()).toBeVisible({ timeout: 10000 });

    const filter = page.getByTestId("select-product-category");
    const options = await filter.locator("option").evaluateAll((all) => all.map((option) => (option as HTMLOptionElement).value));
    const categories = options.filter(Boolean);
    expect(categories.length).toBeGreaterThan(0);
    for (const category of categories) {
      const answer = page.waitForResponse((response) => response.url().includes(`category=${category}`));
      await filter.selectOption(category);
      expect((await answer).status(), category).toBe(200);
      await expect(page.getByRole("alert"), category).toHaveCount(0);
    }
  });

  // The views that ask /health themselves: after a failed check, Retry finds the public demo and starts the browser-only demo.
  for (const view of FIRST_VIEWS.filter((item) => ["Healthcare", "FinTech", "E-Commerce"].includes(item.name))) {
    test(`RO-06 ${view.name}: Retry recovers after a failed health check`, async ({ page }) => {
      const outage = { active: true };
      const hiddenRequests = await openAsPublicDemo(page, outage);
      await page.goto(view.url);

      const error = page.getByRole("alert").filter({ hasText: "health check failed" });
      await expect(error).toBeVisible({ timeout: 10000 });
      outage.active = false;
      await error.getByRole("button", { name: "Retry" }).click();

      await expect(page.getByTestId("domain-demo-note")).toContainText("Demo mode");
      await expect(page.getByRole("alert")).toHaveCount(0);
      expect(hiddenRequests).toEqual([]);
    });
  }
});
