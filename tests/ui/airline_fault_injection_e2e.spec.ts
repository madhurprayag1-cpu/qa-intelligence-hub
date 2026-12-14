import { APIRequestContext, expect, Page, test } from "@playwright/test";
import { FlightBookingPage } from "./pages/FlightBookingPage";
import { holdRequests, injectFault, SERVER_ERROR_DETAIL, settleUi } from "./fixtures/networkFaults";

/**
 * Airline fault injection and unhappy paths (gap review S11).
 *
 * Real journeys: real frontend -> real backend -> PostgreSQL. Only the one
 * API call under test is faulted with page.route (5xx, gateway page, network
 * failure or a held/slow response); each test then heals the fault and
 * proves the user recovers by retrying. Unhappy paths with real data: a
 * route with no flights, and passenger data the backend rejects.
 *
 * KNOWN GAPS (today's behaviour, asserted so a fix must flip the test):
 *   AF-KG-01 A failed search keeps the previous route's results on screen
 *            under the error banner (stale data for a route not asked for).
 *   AF-KG-02 When the initial search on page load fails, the page shows no
 *            results and no error: a blank grid.
 */

const apiBase = process.env.API_BASE_URL || process.env.BACKEND_URL || "http://127.0.0.1:8000";
const SEARCH_API = "**/search/flights**";
const BOOKINGS_API = "**/bookings";
const flightCards = (page: Page) => page.locator('[data-testid^="flight-card-"]');

function syntheticPassenger() {
  const token = `${Date.now()}.${Math.random().toString(36).slice(2, 8)}`;
  return { name: "Fault Injection Passenger", email: `e2e.fault.${token}@synthetic.qahub.io` };
}

/** Opens the booking page and waits for the initial ATH-SKG results, so a
 * fault injected afterwards hits only the user's own request. */
async function openBooking(page: Page): Promise<FlightBookingPage> {
  const booking = new FlightBookingPage(page);
  await booking.goto();
  await expect(flightCards(page).first()).toBeVisible({ timeout: 10000 });
  return booking;
}

async function searchRoute(booking: FlightBookingPage, origin: string, destination: string) {
  await expect(booking.originSelect.locator(`option[value="${origin}"]`)).toBeAttached();
  await booking.originSelect.selectOption(origin);
  await booking.destinationSelect.selectOption(destination);
  await booking.searchButton.click();
}

async function openPassengerForm(page: Page): Promise<FlightBookingPage> {
  const booking = await openBooking(page);
  await booking.selectFirstAvailableFlight();
  return booking;
}

/** Records every booking the real backend created, for teardown. */
function trackCreatedBookings(page: Page): number[] {
  const ids: number[] = [];
  page.on("response", async (response) => {
    if (response.request().method() === "POST" && new URL(response.url()).pathname === "/bookings" && response.status() === 201) {
      const body = await response.json().catch(() => null);
      if (body?.id) ids.push(body.id);
    }
  });
  return ids;
}

async function cancelBookings(request: APIRequestContext, ids: number[]) {
  if (ids.length === 0) return;
  const login = await request.post(`${apiBase}/auth/login`, { data: { email: "admin@qahub.io", password: "admin123" } });
  expect(login.ok()).toBeTruthy();
  const headers = { Authorization: `Bearer ${(await login.json()).access_token}` };
  for (const id of ids) {
    const cancel = await request.post(`${apiBase}/bookings/${id}/cancel`, { headers });
    expect([200, 409]).toContain(cancel.status());
  }
}

test.describe("Airline search under API faults", () => {
  test("AF-01: search 500 shows the server error, never 'no flights', and a retry recovers", async ({ page }) => {
    const booking = await openBooking(page);

    const fault = await injectFault(page, SEARCH_API, { kind: "json-error", status: 500 });
    await searchRoute(booking, "LHR", "JFK");

    const banner = page.getByTestId("error-banner");
    await expect(banner).toBeVisible();
    await expect(banner).toContainText(SERVER_ERROR_DETAIL);
    await expect(banner).not.toContainText(/No active flights/i);
    expect(fault.hits()).toBe(1);

    await fault.heal();
    await booking.searchButton.click();
    await expect(banner).toBeHidden();
    await expect(flightCards(page).first()).toContainText("LHR");
    await expect(flightCards(page).first()).toContainText("JFK");
  });

  test("AF-02: a gateway 502 with a non-JSON body falls back to a readable error", async ({ page }) => {
    const booking = await openBooking(page);
    const fault = await injectFault(page, SEARCH_API, { kind: "gateway-error", status: 502 });

    await searchRoute(booking, "LHR", "JFK");

    const banner = page.getByTestId("error-banner");
    await expect(banner).toContainText("Flight search failed");
    await expect(banner).not.toContainText("<html");
    await fault.heal();
    await booking.searchButton.click();
    await expect(banner).toBeHidden();
    await expect(flightCards(page).first()).toContainText("LHR");
  });

  test("AF-03: a network failure during search shows an error and a retry recovers", async ({ page }) => {
    const booking = await openBooking(page);
    const fault = await injectFault(page, SEARCH_API, { kind: "network-down" });

    await searchRoute(booking, "LHR", "JFK");

    const banner = page.getByTestId("error-banner");
    await expect(banner).toBeVisible();
    // Browser wording differs: Chromium "Failed to fetch", Firefox "NetworkError...", WebKit "Load failed".
    await expect(banner).toContainText(/could not reach the server|fetch|network|load failed/i);
    await fault.heal();
    await booking.searchButton.click();
    await expect(banner).toBeHidden();
    await expect(flightCards(page).first()).toContainText("JFK");
  });

  test("AF-04: a slow search shows a busy, disabled button until the real results arrive", async ({ page }) => {
    const booking = await openBooking(page);
    const slow = await holdRequests(page, SEARCH_API);

    await searchRoute(booking, "LHR", "JFK");
    await slow.arrived;
    await expect(booking.searchButton).toBeDisabled();
    await expect(booking.searchButton.locator(".spinner")).toBeVisible();

    slow.release();
    await expect(booking.searchButton).toBeEnabled();
    await expect(flightCards(page).first()).toContainText("LHR");
    await expect(page.getByTestId("error-banner")).toHaveCount(0);
    await slow.heal();
  });

  test("AF-05: a route with no flights says so and shows no results (real backend)", async ({ page }) => {
    const booking = await openBooking(page);

    const emptySearch = page.waitForResponse(
      (r) => r.url().includes("/search/flights") && r.url().includes("origin=AMS") && r.url().includes("destination=BOM"),
    );
    await searchRoute(booking, "AMS", "BOM");
    const response = await emptySearch;
    expect(response.status()).toBe(200);
    expect(await response.json()).toEqual([]); // seed data has no AMS-BOM schedule

    await expect(page.getByTestId("error-banner")).toContainText(/No active flights found between AMS and BOM/);
    await expect(flightCards(page)).toHaveCount(0);
  });

  test("AF-06: an airport list 500 on load shows an error, and a reload recovers", async ({ page }) => {
    const fault = await injectFault(page, "**/airports", { kind: "json-error", status: 500 });
    const booking = new FlightBookingPage(page);

    await page.goto("/");
    await expect(page.getByTestId("error-banner")).toContainText("Failed to load airports");
    await expect(booking.originSelect.locator("option")).toHaveCount(0);

    await fault.heal();
    await page.reload();
    await expect(booking.originSelect.locator('option[value="ATH"]')).toBeAttached();
    await expect(page.getByTestId("error-banner")).toHaveCount(0);
  });

  test("AF-KG-01 (known gap): a failed search leaves the previous route's results on screen", async ({ page }) => {
    const booking = await openBooking(page);
    const initialCards = flightCards(page);
    await expect(initialCards.first()).toContainText("SKG"); // initial ATH-SKG results

    const fault = await injectFault(page, SEARCH_API, { kind: "json-error", status: 500 });
    await searchRoute(booking, "LHR", "JFK");
    await expect(page.getByTestId("error-banner")).toBeVisible();

    // Today: the ATH-SKG cards stay under the error for an LHR-JFK search.
    await expect(initialCards.first()).toBeVisible();
    await expect(initialCards.first()).toContainText("SKG");
    await expect(initialCards.first()).not.toContainText("JFK");
    await fault.heal();
  });

  test("AF-KG-02 (known gap): a failed initial search leaves a blank grid with no error", async ({ page }) => {
    const fault = await injectFault(page, SEARCH_API, { kind: "json-error", status: 503, detail: "Search unavailable" });
    const booking = new FlightBookingPage(page);
    await booking.goto();

    await expect.poll(() => fault.hits()).toBeGreaterThan(0);
    await settleUi(page);
    // Today: nothing tells the user the search failed.
    await expect(page.getByTestId("error-banner")).toHaveCount(0);
    await expect(flightCards(page)).toHaveCount(0);

    // A manual search after the outage recovers.
    await fault.heal();
    await booking.searchButton.click();
    await expect(flightCards(page).first()).toBeVisible({ timeout: 10000 });
  });
});

test.describe("Airline booking under API faults and invalid passenger data", () => {
  let createdBookings: number[] = [];

  test.beforeEach(async ({ page }) => {
    createdBookings = trackCreatedBookings(page);
  });

  test.afterEach(async ({ request }) => {
    await cancelBookings(request, createdBookings);
  });

  test("BF-01: booking 500 keeps the passenger on the form with an error, and a retry books", async ({ page }) => {
    const booking = await openPassengerForm(page);
    const passenger = syntheticPassenger();
    await booking.passengerNameInput.fill(passenger.name);
    await booking.passengerEmailInput.fill(passenger.email);

    const fault = await injectFault(page, BOOKINGS_API, { kind: "json-error", status: 500 }, { method: "POST" });
    await booking.createBookingButton.click();

    await expect(page.getByTestId("error-banner")).toContainText(SERVER_ERROR_DETAIL);
    await expect(booking.method3DS).toHaveCount(0);
    await expect(booking.passengerNameInput).toHaveValue(passenger.name);
    await expect(booking.passengerEmailInput).toHaveValue(passenger.email);
    expect(fault.hits()).toBe(1);

    await fault.heal();
    await booking.createBookingButton.click();
    await expect(booking.method3DS).toBeVisible();
    await expect(page.getByTestId("error-banner")).toHaveCount(0);
    await expect(page.getByTestId("success-banner")).toContainText(/Booking QAH-/);
    await expect.poll(() => createdBookings.length).toBe(1);
  });

  test("BF-02: a network failure while booking shows an error and a retry books once", async ({ page }) => {
    const booking = await openPassengerForm(page);
    await booking.passengerEmailInput.fill(syntheticPassenger().email);

    const fault = await injectFault(page, BOOKINGS_API, { kind: "network-down" }, { method: "POST" });
    await booking.createBookingButton.click();

    await expect(page.getByTestId("error-banner")).toContainText(/could not reach the server|fetch|network|load failed/i);
    await expect(booking.method3DS).toHaveCount(0);

    await fault.heal();
    await booking.createBookingButton.click();
    await expect(booking.method3DS).toBeVisible();
    await expect.poll(() => createdBookings.length).toBe(1);
  });

  test("BF-03: a slow booking disables the confirm button until the real booking returns", async ({ page }) => {
    const booking = await openPassengerForm(page);
    await booking.passengerEmailInput.fill(syntheticPassenger().email);

    const slow = await holdRequests(page, BOOKINGS_API, { method: "POST" });
    await booking.createBookingButton.click();
    await slow.arrived;
    await expect(booking.createBookingButton).toBeDisabled();

    slow.release();
    await expect(booking.method3DS).toBeVisible();
    await expect.poll(() => createdBookings.length).toBe(1);
    await slow.heal();
  });

  test("BF-04: invalid passenger data is rejected and nothing is booked until it is fixed", async ({ page }) => {
    const booking = await openPassengerForm(page);
    let bookingPosts = 0;
    page.on("request", (r) => {
      if (r.method() === "POST" && new URL(r.url()).pathname === "/bookings") bookingPosts += 1;
    });
    const banner = page.getByTestId("error-banner");

    // 1. Empty name: the browser's required check blocks the submit; no request leaves.
    await booking.passengerNameInput.fill("");
    await booking.createBookingButton.click();
    expect(await booking.passengerNameInput.evaluate((el: HTMLInputElement) => el.validity.valueMissing)).toBe(true);
    await settleUi(page);
    expect(bookingPosts).toBe(0);

    // 2. One-character name passes the browser but the real backend rejects it (422).
    await booking.passengerNameInput.fill("A");
    await booking.passengerEmailInput.fill(syntheticPassenger().email);
    await booking.createBookingButton.click();
    await expect(banner).toContainText(/at least 2 characters/i);
    await expect(booking.method3DS).toHaveCount(0);

    // 3. "qa@local" is a valid HTML email but not a deliverable address: backend 422.
    await booking.passengerNameInput.fill("Valid Passenger");
    await booking.passengerEmailInput.fill("qa@local");
    await booking.createBookingButton.click();
    await expect(banner).toContainText(/valid email address/i);
    await expect(booking.method3DS).toHaveCount(0);
    expect(createdBookings).toHaveLength(0);

    // 4. Corrected data books.
    await booking.passengerEmailInput.fill(syntheticPassenger().email);
    await booking.createBookingButton.click();
    await expect(booking.method3DS).toBeVisible();
    await expect(banner).toHaveCount(0);
    expect(bookingPosts).toBe(3);
    await expect.poll(() => createdBookings.length).toBe(1);
  });
});
