import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { expect, test } from "@playwright/test";
import { signInFromStaffPrompt, startQaEngineerSession } from "./fixtures/staffSession";

async function openQaPlatform(page: import("@playwright/test").Page) {
  await page.locator('[data-testid="tab-qa-platform"]').click();
}

test.describe("QA Platform Intelligence & Quality Gate E2E Suite", () => {
  test.beforeEach(async ({ page }) => {
    await page.goto("/");
    // Switch to QA Platform Tab
    await openQaPlatform(page);
  });

  test("Scenario 1: Inspect QA Architecture Overview and Platform Metrics", async ({ page }) => {
    // Top stats validation: the count comes from the generated catalog (qa-engine/catalog_manager.py),
    // so regenerating the catalog never needs a hand edit here.
    const catalog = JSON.parse(readFileSync(resolve(__dirname, "../catalog/master_catalog.json"), "utf8"));
    await expect(page.locator(".stat-value").first()).toHaveText(String(catalog.summary.total_capabilities));
    // The run card repeats the stored CI run the API returns: result, run ID and short SHA.
    const evidence = JSON.parse(readFileSync(resolve(__dirname, "../../.qa/evidence/latest_evidence.json"), "utf8"));
    const skipped = evidence.skipped_tests ?? 0;
    const passedText = skipped > 0 ? `${evidence.passed_tests} of ${evidence.total_tests} passed, ${skipped} skipped` : "PASSED";
    await expect(page.getByTestId("stat-latest-run-result")).toHaveText(evidence.failed_tests > 0 ? "FAILED" : passedText);
    await expect(page.getByTestId("stat-latest-run-stamp")).toContainText(evidence.run_id);
    await expect(page.getByTestId("stat-latest-run-stamp")).toContainText(evidence.commit_sha.slice(0, 7));

    // Architecture Overview verification
    const overview = page.locator(".card", {
      has: page.getByRole("heading", { name: "Connected Quality Engineering Platform", exact: true }),
    });
    await expect(overview.getByRole("heading", { level: 2 })).toContainText("Connected Quality Engineering Platform");
    await expect(overview).toContainText("1. System Under Test (SUT)");
    await expect(overview).toContainText("2. QA Engine & Gates");
    await expect(overview).toContainText("3. AI Engine & RAG");
    await expect(overview).toContainText("4. CI/CD & Automation");
  });

  test("Scenario 2: Inspect Intentional Defect Engineering Catalog", async ({ page }) => {
    // Navigate to Defects subtab
    await page.locator('[data-testid="qa-subtab-defects"]').click();

    // Verify defect catalog header
    await expect(page.locator("h2.card-title")).toContainText("Engineered Defect Catalog");

    // Assert key intentional defects exist
    await expect(page.locator('[data-testid="defect-card-OVERBOOKING_RACE"]')).toBeVisible();
    await expect(page.locator('[data-testid="defect-card-CALCULATION_DRIFT"]')).toBeVisible();
    await expect(page.locator('[data-testid="defect-card-STALE_INVENTORY"]')).toBeVisible();
    await expect(page.locator('[data-testid="defect-card-UPSTREAM_GATEWAY_TIMEOUT"]')).toBeVisible();
    await expect(page.locator('[data-testid="defect-card-SCHEMA_CONTRACT_VIOLATION"]')).toBeVisible();
  });

  test("Scenario 3: AI RAG Knowledge Assistant & Defect RCA Diagnosis", async ({ page }) => {
    // Navigate to AI subtab
    await page.locator('[data-testid="qa-subtab-ai"]').click();

    // 1. The example question is one the policy text answers
    await expect(page.getByTestId("rag-query-input")).toHaveValue("What does excess baggage cost?");
    await page.getByTestId("rag-query-btn").click();
    await expect(page.getByTestId("rag-result-box")).toContainText("Excess baggage", { ignoreCase: true });
    await expect(page.getByTestId("rag-result-box").locator(".citation-chip").first()).toBeVisible();
    await expect(page.getByTestId("rag-result-box")).not.toContainText("No relevant domain knowledge");

    // Test RAG Query
    await page.locator('[data-testid="rag-query-input"]').fill("What is the baggage policy?");
    await page.locator('[data-testid="rag-query-btn"]').click();

    await expect(page.locator('[data-testid="rag-result-box"]')).toBeVisible();
    await expect(page.locator('[data-testid="rag-result-box"]')).toContainText("Offline mock answer");
    await expect(page.locator('[data-testid="rag-result-box"]')).toContainText("Groundedness Score:");

    // 2. Test Defect RCA assistant
    await page.locator('[data-testid="run-rca-btn"]').click();
    await expect(page.locator('[data-testid="rca-result-box"]')).toBeVisible();
    await expect(page.locator('[data-testid="rca-result-box"]')).toContainText("RCA Findings:");
    await expect(page.locator('[data-testid="rca-result-box"]')).toContainText("Recommended Fix:");
  });

  test("Scenario 4: Interactive Quality Gate Evaluation (Approve vs Block)", async ({ page }) => {
    // Navigate to Quality Gate subtab
    await page.locator('[data-testid="qa-subtab-gate"]').click();

    // 1. Evaluate clean run -> APPROVED. Evaluate is a staff action (P1-6): the
    // passenger demo session is refused, the inline prompt signs in as the demo
    // QA engineer and re-runs the evaluation.
    await page.locator('[data-testid="evaluate-gate-btn"]').click();
    await signInFromStaffPrompt(page, "qa-staff-signin");
    await expect(page.locator('[data-testid="gate-evaluation-result"]')).toBeVisible();
    await expect(page.locator('[data-testid="gate-evaluation-result"]')).toContainText("SIMULATION: RELEASE APPROVED");

    // 2. Simulate 4 failed tests -> BLOCKED
    await page.locator("#gate-failed").fill("4");
    await page.locator('[data-testid="evaluate-gate-btn"]').click();
    await expect(page.locator('[data-testid="gate-evaluation-result"]')).toContainText("SIMULATION: RELEASE BLOCKED");
    await expect(page.locator('[data-testid="gate-evaluation-result"]')).toContainText("Gate Policy Violations:");

    // 3. An approved result does not stay next to other inputs or after an API error
    await page.locator("#gate-failed").fill("0");
    await page.getByTestId("evaluate-gate-btn").click();
    await expect(page.getByTestId("gate-evaluation-result")).toContainText("SIMULATION: RELEASE APPROVED");
    await page.locator("#gate-failed").fill("4");
    await expect(page.getByTestId("gate-evaluation-result")).toHaveCount(0);
    await page.locator("#gate-failed").fill("0");
    await page.route("**/quality-gate/evaluate", (route) => route.fulfill({ status: 500, json: { detail: "synthetic outage" } }));
    await page.getByTestId("evaluate-gate-btn").click();
    await expect(page.getByTestId("error-banner")).toBeVisible();
    await expect(page.getByTestId("gate-evaluation-result")).toHaveCount(0);
  });

  test("Scenario 5: Interactive Regression Impact Simulator, Test Runner & Advisory Release Report", async ({ page }) => {
    // The test runner is a staff action (P1-6): start as the demo QA engineer.
    await startQaEngineerSession(page);
    await openQaPlatform(page);

    // Navigate to Test Runner subtab
    await page.locator('[data-testid="qa-subtab-runner"]').click();

    // 1. Verify Regression Impact Selector
    await expect(page.locator("h2.card-title").first()).toContainText("Regression Impact Selector");
    await expect(page.locator("body")).toContainText("Targeted Test Impact Set");

    // 2. Execute Test Suite
    await page.locator('[data-testid="run-test-suite-btn"]').click();

    // Wait for execution completion
    await expect(page.locator(".stat-value", { hasText: "100% Pass Rate" }).or(page.locator(".stat-label", { hasText: "Suite Duration" }))).toBeVisible({ timeout: 5000 });
    await expect(page.locator("body")).toContainText("Quality Gate Status");

    // 3. Demo telemetry can produce an advisory report, never release approval.
    await page.getByTestId("generate-release-report-btn").click();
    await expect(page.getByText("Template Release Summary Generated", { exact: true })).toBeVisible();
    const report = page.getByTestId("release-advisory-report");
    await expect(report).toContainText("Release assessment: UNVERIFIED");
    await expect(report).toContainText("Deployment is not authorized");
    await expect(report).toContainText("| Security vulnerabilities | Not supplied |");
    await expect(report).toContainText("revision-bound CI checkpoint and required human review");
    await expect(report).not.toContainText("APPROVED FOR RELEASE");
  });

  test("Scenario 6: Rule-based Locator Suggestion & In-process Benchmark", async ({ page }) => {
    // The benchmark is a staff action (P1-6): start as the demo QA engineer.
    await startQaEngineerSession(page);
    await openQaPlatform(page);

    // Navigate to Self-Heal subtab
    await page.locator('[data-testid="qa-subtab-self-heal"]').click();

    // 1. Verify the locator suggestion
    await expect(page.locator("h2.card-title").first()).toContainText("Rule-based Locator Suggestion");
    await page.locator('[data-testid="heal-selector-btn"]').click();
    await expect(page.locator('[data-testid="heal-result-box"]')).toBeVisible({ timeout: 10000 });
    await expect(page.locator('[data-testid="heal-result-box"]')).toContainText("Suggested locator: page.getByTestId('search-flights-btn')");
    await expect(page.locator('[data-testid="heal-result-box"]')).toContainText("Rule score:");

    // 2. Verify the in-process benchmark
    await expect(page.locator("body")).toContainText("In-process Benchmark");
    const [stressResponse] = await Promise.all([
      page.waitForResponse((response) =>
        response.request().method() === "POST" &&
        new URL(response.url()).pathname.endsWith("/qa/performance/stress-test"),
      ),
      page.locator('[data-testid="run-stress-btn"]').click(),
    ]);
    expect(stressResponse.status(), "First stress request must succeed as QA engineer").toBe(200);
    await expect(page.locator('[data-testid="stress-result-box"]')).toBeVisible({ timeout: 10000 });
    await expect(page.locator('[data-testid="stress-result-box"]')).toContainText("THROUGHPUT");
    await expect(page.locator('[data-testid="stress-result-box"]')).toContainText("p95 LATENCY");
  });

  test("Scenario 7: a failed stored run shows as failed, and an API error as unavailable", async ({ page }) => {
    let answer = { status: 200, body: {} as Record<string, unknown> };
    await page.route("**/qa/evidence/latest*", (route) => route.fulfill({ status: answer.status, json: answer.body }));

    answer.body = {
      run_id: "RUN-CI-FAILED",
      total_tests: 20,
      passed_tests: 17,
      failed_tests: 3,
      skipped_tests: 0,
      pass_rate: 85,
      commit_sha: "abcdef0123456789",
      timestamp: "2026-12-20T07:55:56Z",
      records: [],
    };
    await page.reload();
    await openQaPlatform(page);
    await expect(page.getByTestId("stat-latest-run-result")).toHaveText("FAILED");
    await expect(page.getByTestId("stat-card-quality-gate")).toContainText("17 of 20 tests passed, 3 failed");
    await expect(page.getByTestId("stat-latest-run-stamp")).toContainText("RUN-CI-FAILED · abcdef0");

    answer = { status: 500, body: { detail: "synthetic outage" } };
    await page.reload();
    await openQaPlatform(page);
    await expect(page.getByTestId("stat-latest-run-result")).toHaveText("unavailable");
    await expect(page.getByTestId("stat-card-quality-gate")).not.toContainText("PASSED");
  });

  for (const width of [360, 768, 1280]) {
    test(`Scenario 8: QA sub-tabs fit a ${width}px wide screen`, async ({ page }) => {
      await page.setViewportSize({ width, height: 800 });
      for (const subTab of ["overview", "defects", "ai", "gate", "runner", "self-heal", "catalog"]) {
        await page.getByTestId(`qa-subtab-${subTab}`).click();
        await expect(page.getByTestId(`qa-subtab-${subTab}`)).toHaveAttribute("aria-current", "true");
        // Wait for the content that made these two pages wide.
        if (subTab === "runner") await expect(page.locator(".qpv-command-pytest")).toBeVisible();
        if (subTab === "catalog") await expect(page.locator(".qpv-source-test").first()).toBeVisible();
        const { scrollWidth, clientWidth } = await page.evaluate(() => ({
          scrollWidth: document.documentElement.scrollWidth,
          clientWidth: document.documentElement.clientWidth,
        }));
        expect(scrollWidth, `${subTab} is ${scrollWidth}px wide`).toBeLessThanOrEqual(clientWidth);
      }
    });
  }
});
