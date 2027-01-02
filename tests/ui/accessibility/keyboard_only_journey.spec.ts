import { expect, test, type Locator, type Page } from "@playwright/test";

/**
 * Keyboard-only journey (roadmap P3-3, WCAG 2.1.1 Keyboard and 2.4.7 Focus Visible).
 *
 * A user who cannot use a mouse switches domain, opens and leaves the booking
 * tracker, searches flights and picks one, using only Tab, Arrow keys and
 * Enter. No click, fill or selectOption is used after the page has loaded.
 * Each control is reached by tabbing from where focus already is, so the test
 * also proves the tab order reaches it and that keyboard focus is visible.
 *
 * Read-only journey: it saves nothing, so it runs in parallel with any test and
 * on the read-only public demo.
 */
test.use({ colorScheme: "dark", reducedMotion: "reduce" });

/** Most Tab presses one step may take before the control counts as unreachable. */
const MAX_TABS = 40;

async function isFocused(locator: Locator): Promise<boolean> {
  return locator.evaluate((element) => element === document.activeElement).catch(() => false);
}

/** Presses Tab until `target` has focus; fails if it is not reached within MAX_TABS presses. */
async function tabTo(page: Page, target: Locator, name: string): Promise<void> {
  for (let presses = 0; presses <= MAX_TABS; presses += 1) {
    if (await isFocused(target)) {
      // Keyboard focus must be visible where the user is (WCAG 2.4.7).
      expect(await target.evaluate((element) => element.matches(":focus-visible")), `${name} shows a focus ring`).toBe(
        true,
      );
      return;
    }
    await page.keyboard.press("Tab");
  }
  throw new Error(`${name} was not reached with ${MAX_TABS} Tab presses: it is missing from the tab order.`);
}

test.describe("Accessibility: keyboard-only journey @a11y", () => {
  test("A11Y-K1: switch domain, open the tracker, search and pick a flight with the keyboard only", async ({ page }) => {
    await page.goto("/");
    // Preconditions only: the backend answered and the airports are loaded.
    await expect(page.getByTestId("health-status-pill")).toContainText(/Backend: HEALTHY/i, { timeout: 15000 });
    await expect(page.getByTestId("origin-select").locator("option").first()).toBeAttached();

    const airlineDomain = page.getByTestId("domain-select-airline");
    const healthcareDomain = page.getByTestId("domain-select-healthcare");

    // 1. Domain tabs: one tab stop, arrows move focus, Enter selects.
    await tabTo(page, airlineDomain, "Airline domain tab");
    await page.keyboard.press("ArrowRight");
    await expect(healthcareDomain).toBeFocused();
    await expect(airlineDomain).toHaveAttribute("aria-selected", "true");
    await page.keyboard.press("Enter");
    await expect(healthcareDomain).toHaveAttribute("aria-selected", "true");
    await expect(page.getByTestId("healthcare-view")).toBeVisible();

    await page.keyboard.press("ArrowLeft");
    await expect(airlineDomain).toBeFocused();
    await page.keyboard.press("Enter");
    await expect(airlineDomain).toHaveAttribute("aria-selected", "true");
    await expect(page.getByTestId("tab-flights")).toHaveAttribute("aria-current", "true");

    // 2. View menu: open the booking tracker, then come back to flight search.
    const viewMenu = page.getByTestId("airline-view-menu");
    const flightsTab = page.getByTestId("tab-flights");
    const manageTab = page.getByTestId("tab-manage");
    await tabTo(page, viewMenu, "Airline view menu");
    await page.keyboard.press("ArrowDown");
    await expect(flightsTab).toBeFocused();
    await page.keyboard.press("ArrowDown");
    await expect(manageTab).toBeFocused();
    await page.keyboard.press("Enter");
    await expect(manageTab).toHaveAttribute("aria-current", "true");
    await expect(viewMenu).toBeFocused();
    await expect(page.getByTestId("lookup-input")).toBeVisible();

    await page.keyboard.press("ArrowDown");
    await expect(flightsTab).toBeFocused();
    await page.keyboard.press("Escape");
    await expect(viewMenu).toBeFocused();
    await page.keyboard.press("ArrowDown");
    await expect(flightsTab).toBeFocused();
    await page.keyboard.press("Enter");
    await expect(flightsTab).toHaveAttribute("aria-current", "true");

    // 3. Search flights on the default route with Enter on the search button.
    const searchButton = page.getByTestId("search-flights-btn");
    await tabTo(page, searchButton, "Search flights button");
    await page.keyboard.press("Enter");
    const firstFlight = page.locator('[data-testid^="flight-card-"]').first();
    await expect(firstFlight).toBeVisible({ timeout: 10000 });

    // 4. Pick the first flight: its Book button is the next stop after the results.
    const bookFirstFlight = firstFlight.locator('[data-testid^="select-flight-"]');
    await tabTo(page, bookFirstFlight, "Book button of the first flight");
    await page.keyboard.press("Enter");
    await expect(page.getByTestId("passenger-name-input")).toBeVisible();
    await expect(page.getByTestId("synthetic-data-notice")).toHaveCount(0);

    // The passenger form is reachable from the keyboard too.
    await tabTo(page, page.getByTestId("passenger-name-input"), "Passenger name field");
  });
});
