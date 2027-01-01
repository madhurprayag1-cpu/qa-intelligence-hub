import { expect, test, type Page, type Route } from "@playwright/test";

// TEST 14 starts from the dark theme; with nothing saved the theme follows the
// OS colour scheme, so emulate a dark OS setting.
test.use({ colorScheme: "dark" });

// ---------------------------------------------------------------------------
// Mocked evidence answers in the API contract's shape (QaTestPage, QaRunSummary,
// QaTestEvidence): null, "" and [] where a CI snapshot stores nothing.
// ---------------------------------------------------------------------------
const RUN_ID = "RUN-CI-4242-ABCDEF12";
const ROW_COUNT = 25;
const capabilityId = (index: number) => `CAP-AIR-TEST_ROW_${String(index).padStart(2, "0")}`;
const FIRST_ROW = capabilityId(1);
const LAST_ROW = capabilityId(ROW_COUNT);

const testRows = Array.from({ length: ROW_COUNT }, (_, i) => ({
  test_id: capabilityId(i + 1),
  capability_id: capabilityId(i + 1),
  test_name: `Stored test ${i + 1}`,
  domain: "airline",
  layer: "API",
  feature: `Stored test ${i + 1}`,
  priority: null,
  status: "FAIL",
  duration_sec: 0.017,
  duration_ms: 17,
  run_id: RUN_ID,
  timestamp: "2026-12-20T07:54:21Z",
  source_test: `backend/tests/test_airlines.py::test_row_${i + 1}`,
  evidence_available: true,
}));

const testPage = {
  run_id: RUN_ID,
  evidence_freshness: {
    status: "UNKNOWN",
    snapshot_commit_sha: "abcdef1234567890",
    serving_commit_sha: null,
    snapshot_timestamp: "2026-12-20T07:55:56Z",
    message: "Stored execution results.",
  },
  total: ROW_COUNT,
  passed: 0,
  failed: ROW_COUNT,
  passed_count: 0,
  failed_count: ROW_COUNT,
  skipped: 0,
  blocked: 0,
  page: 1,
  limit: ROW_COUNT,
  total_pages: 1,
  items: testRows,
  tests: testRows,
};

const failedCounts = { total: ROW_COUNT, passed: 0, failed: ROW_COUNT };
const failedRun = {
  run_id: RUN_ID,
  transaction_id: "",
  execution_id: "",
  status: "FAIL",
  overall_status: "FAIL",
  environment: "github_actions_ci",
  commit_sha: "abcdef1234567890",
  branch: "",
  timestamp: "2026-12-20T07:55:56Z",
  start_time: "",
  end_time: "",
  duration_sec: 618.33,
  duration_seconds: 618.33,
  duration_formatted: "618.33s",
  total_capabilities: 1,
  total_tests: ROW_COUNT,
  passed: 0,
  failed: ROW_COUNT,
  skipped: 0,
  blocked: 0,
  passed_tests: 0,
  failed_tests: ROW_COUNT,
  skipped_tests: 0,
  pass_rate: 0,
  domains: { airline: failedCounts },
  domain_breakdown: { airline: failedCounts },
  domains_executed: ["airline"],
  layers: { API: failedCounts },
  layer_breakdown: { API: failedCounts },
  layers_executed: ["API"],
  quality_gate: { policy: "", passed: false, status: "NOT_RECORDED", audit_mode: "" },
  quality_gate_result: "NOT_RECORDED",
  evidence_status: "RECORDED",
  evidence_available: true,
};

const check = (index: number) => ({
  assertion_index: index,
  name: `Stored check ${index}`,
  expected: "HTTP 200",
  actual: "HTTP 500",
  status: "FAIL",
});

const evidenceFor = (testId: string) => ({
  capability_id: testId,
  test_id: testId,
  test_name: "Stored test",
  domain: "AIRLINE",
  layer: "API",
  feature: "Stored test",
  priority: null,
  status: "FAIL",
  source_file: "backend/tests/test_airlines.py",
  source_function: "test_row",
  run_id: RUN_ID,
  execution_id: "",
  duration_sec: 0.017,
  duration_ms: 17,
  duration_recorded: true,
  timestamp: "2026-12-20T07:54:21Z",
  environment: "github_actions_ci",
  commit_sha: "abcdef1234567890",
  http_method: null,
  endpoint: null,
  response_status: null,
  response_validation: null,
  // The first row has no stored checks; every other row has more than fit on the screen.
  assertions: testId === FIRST_ROW ? [] : Array.from({ length: 20 }, (_, i) => check(i)),
  preconditions: null,
  expected_result: "Test completes with all assertions passing",
  actual_result: "Test failed",
  defect_association: null,
  failure_reason: "AssertionError: 500 != 200",
  evidence_artifact: "GitHub Actions CI run #4242; JUnit XML testcase backend.tests.test_airlines::test_row",
  sensitive_data_masked: false,
});

async function mockEvidenceApi(page: Page): Promise<void> {
  const answer = (route: Route) => {
    const path = new URL(route.request().url()).pathname;
    if (path.endsWith("/qa/tests") || path.endsWith("/tests")) return route.fulfill({ json: testPage });
    if (path.endsWith("/qa/runs")) {
      return route.fulfill({ json: { total: 1, page: 1, limit: 50, total_pages: 1, runs: [failedRun] } });
    }
    if (path.includes("/qa/tests/")) {
      return route.fulfill({ json: evidenceFor(decodeURIComponent(path.split("/qa/tests/")[1])) });
    }
    return route.fulfill({ json: failedRun });
  };
  await page.route(/\/qa\/(tests|runs)([/?]|$)/, answer);
}

async function openQaTab(page: Page, subtab: "tests" | "runs"): Promise<void> {
  await page.getByTestId("tab-qa-platform").click();
  await page.getByTestId(`qa-subtab-${subtab}`).click();
}

/** Where the keyboard focus is, seen from the open dialog. "none" is the browser's own controls. */
function focusPlace(page: Page): Promise<string> {
  return page.evaluate(() => {
    const active = document.activeElement;
    if (!active || active === document.body) return "none";
    return active.closest('[data-testid="test-evidence-modal"]') ? "dialog" : "page behind";
  });
}

test.describe("Booking Authorization & Test Evidence Explorer E2E", () => {
  test.beforeEach(async ({ page }) => {
    await page.goto("/");
    await page.evaluate(() => localStorage.clear());
    await page.reload();
    await expect(page.locator('[data-testid="health-status-pill"]')).toBeVisible({ timeout: 15000 });
  });

  // ==========================================================================
  // OBJECTIVE 1: BOOKING AUTHORIZATION BEARER TOKEN
  // ==========================================================================

  test("TEST 1: Production booking UI renders with no login, no password, and no manual token field", async ({
    page,
  }) => {
    // 1. Verify no login or password form exists anywhere on screen
    await expect(page.locator('input[type="password"]')).toHaveCount(0);
    await expect(page.locator('input[type="email"][data-testid="login-email"]')).toHaveCount(0);
    await expect(page.locator('input[placeholder*="bearer" i]')).toHaveCount(0);
    await expect(page.locator('input[placeholder*="token" i]')).toHaveCount(0);
    await expect(page.locator('button:has-text("Sign In")')).toHaveCount(0);
    await expect(page.locator('button:has-text("Log In")')).toHaveCount(0);

    // 2. Verify search form is immediately accessible
    await expect(page.locator('[data-testid="origin-select"]')).toBeVisible();
    await expect(page.locator('[data-testid="destination-select"]')).toBeVisible();
    await expect(page.locator('[data-testid="search-flights-btn"]')).toBeVisible();

    // 3. Verify no authorization error banner
    await expect(page.locator('[data-testid="error-banner"]')).toHaveCount(0);
  });

  test("TEST 2: Complete booking flow with server-controlled demo authorization and no bearer token error", async ({
    page,
  }) => {
    // 1. Let the initial date-scoped inventory request settle before interacting.
    // This prevents an in-flight startup request from masking the user-triggered search.
    const flightCard = page.locator('[data-testid^="flight-card-"]').first();
    await expect(flightCard).toBeVisible({ timeout: 15000 });

    // 2. Select route and verify the actual search response for that route/date.
    const originSelect = page.locator('[data-testid="origin-select"]');
    await expect(originSelect.locator('option[value="ATH"]')).toBeAttached();
    await expect(page.locator('[data-testid="destination-select"] option[value="SKG"]')).toBeAttached();
    await originSelect.selectOption("ATH");
    await page.locator('[data-testid="destination-select"]').selectOption("SKG");
    const travelDate = await page.getByTestId("travel-date-input").inputValue();
    const searchResponsePromise = page.waitForResponse((response) => {
      const url = new URL(response.url());
      return (
        url.pathname.endsWith("/search/flights") &&
        url.searchParams.get("origin") === "ATH" &&
        url.searchParams.get("destination") === "SKG" &&
        url.searchParams.get("travel_date") === travelDate
      );
    });
    await page.locator('[data-testid="search-flights-btn"]').click();
    const searchResponse = await searchResponsePromise;
    expect(searchResponse.ok(), `Flight search failed: HTTP ${searchResponse.status()}`).toBeTruthy();
    const searchResults = await searchResponse.json();
    expect(
      searchResults.length,
      `No flights returned for ATH-SKG on ${travelDate}`
    ).toBeGreaterThan(0);

    // 3. Select flight
    await expect(flightCard).toBeVisible({ timeout: 15000 });
    await page.locator('button[data-testid^="select-flight-"]').first().click();

    // 3. Passenger Details Form -> Confirm Booking without manual auth input
    await expect(page.locator('[data-testid="passenger-name-input"]')).toBeVisible();
    await page.locator('[data-testid="create-booking-btn"]').click();

    // 4. Verify booking confirmed, zero bearer-token errors
    await expect(page.locator('[data-testid="error-banner"]')).toHaveCount(0);
    await expect(page.locator('[data-testid="success-banner"]')).toContainText("confirmed");

    // 5. Payment processing with synthetic demo card details
    await expect(page.locator('[data-testid="pay-btn"]')).toBeVisible({ timeout: 10000 });
    await page.getByTestId("payment-cardholder").fill("QA Demo Passenger");
    await page.getByTestId("payment-card-number").fill("4242 4242 4242 4242");
    const now = new Date();
    await page.getByTestId("payment-card-expiry").fill(`${String(now.getMonth() + 1).padStart(2, "0")}/${String((now.getFullYear() + 2) % 100).padStart(2, "0")}`);
    await page.getByTestId("payment-card-cvc").fill("123");
    await page.locator('[data-testid="pay-btn"]').click();

    // 6. Verify receipt reached
    await expect(page.locator('[data-testid="receipt-card"]')).toBeVisible({ timeout: 10000 });
    await expect(page.locator('[data-testid="error-banner"]')).toHaveCount(0);
  });

  // ==========================================================================
  // OBJECTIVE 2: AUTOMATED TEST CASE EVIDENCE EXPLORER
  // ==========================================================================

  test("TEST 3: Open Automated Test Cases by clicking stat card and verify test list", async ({ page }) => {
    // 1. Go to QA Platform
    await page.locator('[data-testid="tab-qa-platform"]').click();

    // 2. Assert the browser uses same-origin API routing in production-like hosting.
    const apiRequest = page.waitForRequest((request) => request.url().includes("/qa/tests"));
    await page.locator('[data-testid="qa-subtab-tests"]').click();
    const request = await apiRequest;
    const requestUrl = new URL(request.url());
    const pageUrl = new URL(page.url());

    // Local CI intentionally serves the React dev app from localhost while the
    // FastAPI backend runs on another port: VITE_API_BASE_URL when it is set (the
    // frontend reads the same variable), else 127.0.0.1:8000. Production/preview
    // deployments must use same-origin Vercel rewrites.
    if (pageUrl.hostname === "localhost" || pageUrl.hostname === "127.0.0.1") {
      const apiBase = process.env.VITE_API_BASE_URL?.trim() || "http://127.0.0.1:8000";
      expect(requestUrl.origin).toBe(new URL(apiBase).origin);
    } else {
      expect(requestUrl.origin).toBe(pageUrl.origin);
    }

    // 3. Click the top "Automated Test Cases" stat card
    const statCard = page.locator('[data-testid="stat-card-automated-tests"]');
    await expect(statCard).toBeVisible();
    await statCard.click();

    // 4. Verify Test Explorer opens
    await expect(page.locator('[data-testid="test-explorer-container"]')).toBeVisible({ timeout: 15000 });
    await expect(page.locator('[data-testid="test-evidence-table"]')).toBeVisible({ timeout: 15000 });

    // Verify rows render from real backend evidence
    const rows = page.locator('[data-testid="test-evidence-table"] tbody tr');
    await expect(rows.first()).toBeVisible({ timeout: 10000 });
    const count = await rows.count();
    expect(count).toBeGreaterThan(0);
  });

  test("TEST 4: Select PASSED filter and verify genuine passed test count", async ({ page }) => {
    await page.locator('[data-testid="tab-qa-platform"]').click();
    await page.locator('[data-testid="qa-subtab-tests"]').click();

    // Click PASSED filter
    await page.locator('[data-testid="filter-status-passed"]').click();

    // Verify the filtered stored outcomes are PASS; green is reserved for independently verified proof.
    const rows = page.locator('[data-testid="test-evidence-table"] tbody tr');
    await expect(rows.first()).toBeVisible({ timeout: 10000 });

    const badges = page.locator('[data-testid="test-evidence-table"] tbody tr [data-testid^="test-status-"]');
    const badgeCount = await badges.count();
    expect(badgeCount).toBeGreaterThan(0);
    for (const badge of await badges.all()) {
      await expect(badge).toHaveText("PASSED");
      const proof = await badge.locator("..").getAttribute("data-proof-status");
      await expect(badge).toHaveClass(proof === "verified" ? /badge-success/ : /badge-warning/);
    }
  });

  test("TEST 5: Click one passed test to open detailed Test Evidence drawer", async ({ page }) => {
    await page.locator('[data-testid="tab-qa-platform"]').click();
    await page.locator('[data-testid="qa-subtab-tests"]').click();

    // Find first evidence button and click
    const evidenceBtn = page.locator('button[data-testid^="view-evidence-btn-"]').first();
    await expect(evidenceBtn).toBeVisible({ timeout: 10000 });
    await evidenceBtn.click();

    // Verify modal drawer opens
    await expect(page.locator('[data-testid="test-evidence-modal"]')).toBeVisible();
    await expect(page.locator("#evidence-modal-title")).toBeVisible();
    await expect(page.locator(".evidence-body")).toBeVisible();
    await expect(page.getByTestId("evidence-result")).toHaveText(/^(PASSED|FAILED|SKIPPED|BLOCKED|UNKNOWN)$/);
    await expect(page.getByTestId("evidence-ci-link")).toHaveAttribute("href", /\/actions\/runs\/\d+$/);
  });

  test("TEST 6A: API failure is shown as unavailable, never as zero tests", async ({ page }) => {
    await page.route("**/qa/tests**", async (route) => {
      await route.fulfill({
        status: 503,
        contentType: "application/json",
        body: JSON.stringify({ detail: "Evidence service unavailable" }),
      });
    });

    await page.locator('[data-testid="tab-qa-platform"]').click();
    await page.locator('[data-testid="qa-subtab-tests"]').click();

    await expect(page.locator('[data-testid="test-explorer-unavailable"]')).toBeVisible({ timeout: 10000 });
    await expect(page.locator('[data-testid="test-explorer-error"]')).toContainText("Failed to fetch QA tests");
    await expect(page.locator('[data-testid="test-empty-state"]')).toHaveCount(0);
  });

  test("TEST 6: Evidence drawer shows the stored checks, or says that none were stored", async ({ page }) => {
    await mockEvidenceApi(page);
    await openQaTab(page, "tests");

    // A record without stored checks: no HTTP block and no made-up check.
    await page.getByTestId(`view-evidence-btn-${FIRST_ROW}`).click();
    const dialog = page.getByTestId("test-evidence-modal");
    await expect(page.getByTestId("evidence-no-checks")).toHaveText("This run stored no per-check details.");
    await expect(page.getByTestId("evidence-result")).toHaveText("FAILED");
    await expect(dialog).toContainText("Failure reason: AssertionError: 500 != 200");
    await expect(page.getByTestId("evidence-http")).toHaveCount(0);
    await expect(page.getByTestId("assertion-item-0")).toHaveCount(0);
    await page.getByTestId("close-evidence-modal").click();
    await expect(dialog).toHaveCount(0);

    // A record with stored checks: expected and actual of each one.
    await page.getByTestId(`view-evidence-btn-${LAST_ROW}`).click();
    const firstAssertion = page.getByTestId("assertion-item-0");
    await expect(page.getByTestId("test-assertion-list")).toBeVisible();
    await expect(firstAssertion).toContainText("FAILED");
    await expect(firstAssertion).toContainText("Expected: HTTP 200");
    await expect(firstAssertion).toContainText("Actual: HTTP 500");
  });

  test("TEST 6D: A failed load is not called a missing result, and Retry keeps the focus in the dialog", async ({ page }) => {
    await mockEvidenceApi(page);
    let status = 503;
    await page.route(/\/qa\/tests\/[^?]+/, (route) =>
      status === 200 ? route.fallback() : route.fulfill({ status, json: { detail: "synthetic answer" } }),
    );
    await openQaTab(page, "tests");
    await page.getByTestId(`view-evidence-btn-${LAST_ROW}`).click();

    const error = page.getByTestId("evidence-load-error");
    await expect(error).toContainText("Could not load the stored result.");
    status = 404;
    await error.getByRole("button", { name: "Retry" }).click();
    await expect(error).toContainText("No stored result for");
    await expect(error).not.toContainText("Could not load");

    status = 200;
    await error.getByRole("button", { name: "Retry" }).press("Enter");
    await expect(page.getByTestId("evidence-result")).toBeVisible();
    await expect(page.locator("#evidence-modal-title")).toBeFocused();
  });

  test("TEST 6B: An API failure leaves no result or count on the summary cards", async ({ page }) => {
    await page.route(/\/qa\/tests(\?|$)/, (route) => route.fulfill({ status: 503, json: { detail: "down" } }));
    await openQaTab(page, "tests");
    await expect(page.getByTestId("test-explorer-unavailable")).toBeVisible({ timeout: 10000 });
    await expect(page.getByTestId("test-explorer-run")).toHaveText("Stored run: unavailable");
    await expect(page.locator(".test-explorer-container .stat-value")).toHaveText(Array(4).fill("unavailable"));
  });

  test("TEST 6C: Evidence drawer shows the stored facts of a real record and no generated check", async ({ page }) => {
    await page.locator('[data-testid="tab-qa-platform"]').click();
    await page.locator('[data-testid="qa-subtab-tests"]').click();

    const evidenceBtn = page.locator('button[data-testid^="view-evidence-btn-"]').first();
    await expect(evidenceBtn).toBeVisible({ timeout: 10000 });
    const detailResponse = page.waitForResponse((response) => /\/qa\/tests\/[^?]+/.test(response.url()));
    await evidenceBtn.click();
    const response = await detailResponse;
    expect(response.ok(), `Evidence request failed: HTTP ${response.status()}`).toBeTruthy();
    const evidence = await response.json();

    // The drawer shows what the stored record says: run, revision, environment, source and artifact.
    const drawer = page.getByTestId("test-evidence-modal");
    expect(evidence.run_id).toMatch(/^RUN-/);
    expect(evidence.commit_sha).toMatch(/^[0-9a-f]{40}$/);
    await expect(drawer).toContainText(evidence.run_id);
    await expect(drawer).toContainText(evidence.commit_sha.substring(0, 7));
    for (const stored of [evidence.test_name, evidence.environment, evidence.source_file, evidence.evidence_artifact]) {
      expect(stored).toBeTruthy();
      await expect(drawer).toContainText(stored);
    }

    // Stored snapshots hold no per-check details and no request, so none may appear.
    await expect(page.getByTestId("evidence-no-checks")).toBeVisible();
    await expect(page.getByTestId("evidence-http")).toHaveCount(0);
    await expect(page.locator('[data-testid^="assertion-item-"]')).toHaveCount(0);
    await expect(drawer).not.toContainText(/HTTP \d{3}/);
    await expect(drawer).toContainText(`Expected: ${evidence.expected_result}`);
    await expect(drawer).toContainText(`Actual: ${evidence.actual_result}`);

    // Close modal
    await page.locator('[data-testid="close-evidence-modal"]').click();
    await expect(drawer).toHaveCount(0);
  });

  // ==========================================================================
  // OBJECTIVE 3: RUN / TRANSACTION / CAPABILITY EXPLORER
  // ==========================================================================

  test("TEST 7 & 8: Open Run Explorer and select an execution run", async ({ page }) => {
    await page.locator('[data-testid="tab-qa-platform"]').click();
    await page.locator('[data-testid="qa-subtab-runs"]').click();

    // Verify Run Explorer view
    await expect(page.locator('[data-testid="run-explorer-container"]')).toBeVisible();
    await expect(page.locator('[data-testid="runs-list-panel"]')).toBeVisible();

    // Select first run
    const firstRunItem = page.locator('[data-testid^="run-item-"]').first();
    await expect(firstRunItem).toBeVisible({ timeout: 10000 });
    await firstRunItem.click();

    // Verify run summary view
    await expect(page.locator('[data-testid="run-summary-view"]')).toBeVisible();
  });

  test("TEST 9: Verify run summary metadata and result", async ({ page }) => {
    await page.locator('[data-testid="tab-qa-platform"]').click();
    await page.locator('[data-testid="qa-subtab-runs"]').click();

    await expect(page.locator('[data-testid="run-summary-view"]')).toBeVisible({ timeout: 10000 });
    await expect(page.locator('[data-testid="run-summary-view"]')).toContainText("RUN SUMMARY");
    await expect(page.getByTestId("run-result")).toHaveText(/^(PASSED|FAILED)$/);
    await expect(page.getByTestId("run-summary-view")).toContainText(/\d+ of \d+ tests passed/);
    await expect(page.getByTestId("run-ci-link")).toHaveAttribute("href", /\/actions\/runs\/\d+$/);
  });

  test("TEST 9B: A failed run reads failed in the run list, the summary and the test table", async ({ page }) => {
    await mockEvidenceApi(page);
    await openQaTab(page, "runs");

    await expect(page.getByTestId("run-result")).toHaveText("FAILED");
    await expect(page.getByTestId(`run-item-${RUN_ID}`)).toContainText("FAILED");
    await expect(page.locator(".rx-table tbody tr").first()).toContainText("FAILED");
    await expect(page.getByTestId("run-explorer-container")).not.toContainText(/PASSED|100%|Gate|Txn/);
  });

  test("TEST 10: Open a domain breakdown card and filter run tests", async ({ page }) => {
    await page.locator('[data-testid="tab-qa-platform"]').click();
    await page.locator('[data-testid="qa-subtab-runs"]').click();

    // Find Airline domain card
    const airlineDomainCard = page.locator('[data-testid="domain-card-airline"]');
    await expect(airlineDomainCard).toBeVisible({ timeout: 10000 });
    await airlineDomainCard.click();
    await expect(page.locator("body")).toContainText("Domain: airline");
  });

  test("TEST 11: Open a layer filter and verify test suite isolation", async ({ page }) => {
    await page.locator('[data-testid="tab-qa-platform"]').click();
    await page.locator('[data-testid="qa-subtab-runs"]').click();

    const layerBtn = page.locator('button[data-testid^="layer-btn-"]').first();
    await expect(layerBtn).toBeVisible({ timeout: 10000 });
    await layerBtn.click();
    await expect(page.locator("body")).toContainText("Layer:");
  });

  test("TEST 12: Direct Capability ID search retrieves metadata and the latest stored result", async ({ page }) => {
    await page.locator('[data-testid="tab-qa-platform"]').click();
    await page.locator('[data-testid="qa-subtab-runs"]').click();

    // Search capability ID
    const searchInput = page.locator('[data-testid="cap-search-input"]');
    await expect(searchInput).toBeVisible({ timeout: 15000 });
    await searchInput.fill("CAP-AIR-TEST_LIST_AIRLINES");
    await page.locator('[data-testid="cap-search-btn"]').click();

    // Verify searched capability details card
    await expect(page.locator('[data-testid="searched-cap-details"]')).toBeVisible({ timeout: 15000 });
    await expect(page.locator('[data-testid="searched-cap-details"]')).toContainText("CAP-AIR-TEST_LIST_AIRLINES");
    await expect(page.locator('[data-testid="searched-cap-details"]')).toContainText("Latest stored result");
  });

  test("TEST 13: Open execution evidence from run drill-down table", async ({ page }) => {
    await page.locator('[data-testid="tab-qa-platform"]').click();
    await page.locator('[data-testid="qa-subtab-runs"]').click();

    const viewEvidenceBtn = page.locator('button[data-testid^="view-run-evidence-"]').first();
    await expect(viewEvidenceBtn).toBeVisible({ timeout: 15000 });
    await viewEvidenceBtn.click();

    // Verify the evidence dialog opens with the stored record
    await expect(page.getByRole("dialog")).toBeVisible({ timeout: 10000 });
    await expect(page.getByRole("dialog")).toContainText("Recorded checks");
  });

  test("TEST 14: Switch Light/Dark mode and verify UI remains completely functional and accessible", async ({
    page,
  }) => {
    // 1. Initial dark mode
    await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");

    // 2. Click theme toggle -> switch to light mode
    await page.locator('[data-testid="theme-toggle-btn"]').click();
    await expect(page.locator("html")).toHaveAttribute("data-theme", "light");

    // 3. Open Test Explorer in light mode
    await page.locator('[data-testid="tab-qa-platform"]').click();
    await page.locator('[data-testid="qa-subtab-tests"]').click();
    await expect(page.locator('[data-testid="test-explorer-container"]')).toBeVisible({ timeout: 15000 });
    await expect(page.locator('[data-testid="test-evidence-table"]')).toBeVisible({ timeout: 15000 });

    // 4. Open Run Explorer in light mode
    await page.locator('[data-testid="qa-subtab-runs"]').click();
    await expect(page.locator('[data-testid="run-explorer-container"]')).toBeVisible();

    // 5. Toggle back to dark mode
    await page.locator('[data-testid="theme-toggle-btn"]').click();
    await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
  });

  // ==========================================================================
  // EVIDENCE DIALOGS: POSITION AND KEYBOARD, PAGE WIDTH
  // ==========================================================================

  for (const size of [
    { width: 1280, height: 800 },
    { width: 360, height: 740 },
  ]) {
    for (const view of [
      { subtab: "tests", name: "Test Explorer", button: "view-evidence-btn" },
      { subtab: "runs", name: "Run Explorer", button: "view-run-evidence" },
    ] as const) {
      test(`TEST 15: ${view.name} evidence dialog is in view and works by keyboard at ${size.width}px`, async ({
        page,
      }) => {
        await page.setViewportSize(size);
        await mockEvidenceApi(page);
        await openQaTab(page, view.subtab);

        for (const row of [FIRST_ROW, LAST_ROW]) {
          const opener = page.getByTestId(`${view.button}-${row}`);
          await opener.focus();
          await page.keyboard.press("Enter");

          const dialog = page.getByRole("dialog", { name: "Stored test" });
          const close = page.getByTestId("close-evidence-modal");
          await expect(page.getByTestId("evidence-result")).toHaveText("FAILED");
          await expect(dialog).toBeInViewport({ ratio: 1 });
          await expect(close).toBeInViewport({ ratio: 1 });

          // Focus moves into the dialog and never reaches the page behind it.
          await expect(close).toBeFocused();
          for (let press = 0; press < 4; press++) {
            await page.keyboard.press("Tab");
            expect(await focusPlace(page)).not.toBe("page behind");
          }

          // The close button stays in view at the end of a long record.
          await page.locator(".evidence-body > :last-child").evaluate((el) => el.scrollIntoView({ block: "end" }));
          await expect(close).toBeInViewport({ ratio: 1 });

          await page.keyboard.press("Escape");
          await expect(page.getByTestId("test-evidence-modal")).toHaveCount(0);
          await expect(opener).toBeFocused();
        }
      });
    }
  }

  for (const width of [360, 768, 1280]) {
    test(`TEST 16: Test Explorer and Run Explorer do not widen the page at ${width}px`, async ({ page }) => {
      await page.setViewportSize({ width, height: 900 });
      for (const view of [
        { subtab: "tests", firstRow: '[data-testid="test-evidence-table"] tbody tr' },
        { subtab: "runs", firstRow: ".rx-table tbody tr" },
      ] as const) {
        await openQaTab(page, view.subtab);
        await expect(page.locator(view.firstRow).first()).toBeVisible({ timeout: 15000 });
        // The view's own right edge: another part of the page may still be wider on its own.
        const overflow = await page
          .locator(".test-explorer-container, .run-explorer-container")
          .evaluate((view) => {
            const limit = document.documentElement.clientWidth;
            return [view, ...view.querySelectorAll(":scope > *, .rx-main-grid > *")]
              .map((el) => Math.round(el.getBoundingClientRect().right - limit))
              .filter((extra) => extra > 0);
          });
        expect(overflow, `${view.subtab}: pixels past the ${width}px page`).toEqual([]);
      }
    });
  }
});
