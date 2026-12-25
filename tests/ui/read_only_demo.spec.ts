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

/** Switches the page to public-demo mode; returns the hidden-record requests the page made. */
async function openAsPublicDemo(page: Page): Promise<string[]> {
  const hiddenRequests: string[] = [];
  await page.route(/\/health$/, async (route) => {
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

/** One first view: where it is, what proves it finished loading, and its notice (if it hides records). */
const FIRST_VIEWS = [
  { name: "Flight search", url: "/?domain=airline&tab=flights", loaded: '[data-testid="origin-select"] option' },
  { name: "Booking tracker", url: "/?domain=airline&tab=manage", loaded: '[data-testid="lookup-hidden"]', notice: "lookup-hidden" },
  { name: "Healthcare", url: "/?domain=healthcare&tab=flights", loaded: '[data-testid="select-practitioner"] option', notice: "healthcare-records-hidden" },
  { name: "FinTech", url: "/?domain=fintech&tab=flights", loaded: '[data-testid="fintech-accounts-hidden"]', notice: "fintech-accounts-hidden" },
  { name: "E-Commerce", url: "/?domain=ecommerce&tab=flights", loaded: '[data-testid^="product-card-"]', notice: "ecommerce-orders-hidden" },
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
      if ("notice" in view) {
        await expect(page.getByTestId(view.notice)).toContainText("Hidden in the public demo");
      }
      await expect(page.getByRole("alert")).toHaveCount(0);
      await expect(page.getByRole("button", { name: "Retry" })).toHaveCount(0);
      expect(hiddenRequests).toEqual([]);
    });
  }

  test("RO-02: the booking lookup says it is hidden instead of 'Not found'", async ({ page }) => {
    await openAsPublicDemo(page);
    await page.goto("/?domain=airline&tab=manage");

    await expect(page.getByTestId("lookup-hidden")).toContainText("Hidden in the public demo");
    await expect(page.getByTestId("lookup-input")).toBeDisabled();
    await expect(page.getByTestId("lookup-btn")).toBeDisabled();
    await expect(page.getByText(/not found/i)).toHaveCount(0);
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

    await expect(page.getByTestId("healthcare-records-hidden")).toBeVisible();
    await page.getByTestId("submit-dosage-btn").click();
    await expect(page.getByTestId("dosage-single-dose")).toHaveText("314 mg");
    await expect(page.getByRole("alert")).toHaveCount(0);
  });
});
