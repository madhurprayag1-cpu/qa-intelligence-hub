import { expect, test } from "@playwright/test";
import { waitForAnimationsToEnd } from "./fixtures/layout";
import { holdRequests } from "./fixtures/networkFaults";
import { LlmEvalPage } from "./pages/LlmEvalPage";

/**
 * Live LLM evaluation panel (gap review S25) on the QA Platform's AI sub-tab.
 * LLM-1 reads the real backend, whose answer depends on whether a report or
 * history is committed; the others stub GET /qa/llm-eval/latest with
 * synthetic data so they never depend on a real run.
 */

const SOURCES = { config_file: ".qa/live-llm-eval.json", report_file: null, history_file: null };
const CONFIGURED = {
  provider: "gemini",
  model: "gemini-3.1-flash-lite",
  budget_usd: 0.25,
  min_case_pass_rate: 0.8,
  domain_thresholds: { airline: 0.7, fintech: 0.66 },
};

const SYNTHETIC_RESULTS = {
  state: "results",
  message: "Latest run from .qa/live-llm-eval-report.json.",
  sources: { ...SOURCES, report_file: ".qa/live-llm-eval-report.json", history_file: ".qa/live-llm-eval-history.json" },
  thresholds_from: "report",
  configured: CONFIGURED,
  run: {
    run_id: "1000001",
    revision: "0123456789abcdef0123456789abcdef01234567",
    evaluated_at: "2026-01-15T03:43:00+00:00",
    status: "passed",
    passed: true,
    provider: "gemini",
    model: "gemini-3.1-flash-lite",
    model_version_reported: "synthetic-model-version",
    prompt_set_hash: "sha256:00000000000000000000000000000000",
    evaluated_cases: 10,
    total_cases: 10,
    passed_cases: 9,
  },
  thresholds: [{ name: "case_pass_rate", threshold: 0.8, actual: 0.9, passed: true }],
  domains: [
    { name: "airline", cases: 6, passed_cases: 6, pass_rate: 1, threshold: 0.7, passed: true },
    { name: "fintech", cases: 3, passed_cases: 2, pass_rate: 0.6667, threshold: 0.66, passed: true },
  ],
  usage: { model_calls: 10, input_tokens_est: 5000, output_tokens_est: 800, cost_usd_est: 0.0042, budget_usd: 0.25 },
  cost_is_estimate: true,
  trend: [
    { run_id: "1000000", evaluated_at: "2026-01-14T03:43:00+00:00", status: "failed", case_pass_rate: 0.7, cost_usd_est: 0.004 },
    { run_id: "1000001", evaluated_at: "2026-01-15T03:43:00+00:00", status: "passed", case_pass_rate: 0.9, cost_usd_est: 0.0042 },
  ],
};

test.describe("Live LLM evaluation panel @llm-eval", () => {
  test("LLM-1: the real backend answers without an error", async ({ page }) => {
    const llmEval = new LlmEvalPage(page);
    await llmEval.openAiTab();

    // No result is committed yet: the panel stays out. Once one is: heading and verdict.
    await expect(llmEval.emptyState).toHaveCount(0);
    await expect(llmEval.errorAlert).toHaveCount(0);
    if ((await llmEval.panel.count()) > 0) {
      await expect(llmEval.panel.getByRole("heading", { name: "Live LLM evaluation" })).toBeVisible();
      await expect(llmEval.verdict).toBeVisible();
    }
  });

  test("LLM-2: scores vs thresholds per domain, verdict, model, cost and trend", async ({ page }) => {
    const llmEval = new LlmEvalPage(page);
    await llmEval.stubLatest(SYNTHETIC_RESULTS);
    await llmEval.goto();

    await expect(llmEval.verdict).toHaveText("PASSED");
    await expect(llmEval.model).toContainText("gemini / gemini-3.1-flash-lite (reported version synthetic-model-version)");
    await expect(llmEval.cost).toContainText("$0.0042 of $0.2500 budget");
    await expect(llmEval.domainRow("airline")).toContainText("1 (6/6)");
    await expect(llmEval.domainRow("fintech")).toContainText("0.667 (2/3)");
    await expect(llmEval.domainRow("fintech").getByTestId("llm-eval-domain-result")).toHaveText("Pass");
    await expect(llmEval.thresholds).toContainText("case_pass_rate");
    await expect(llmEval.trend.getByTestId("llm-eval-trend-row")).toHaveCount(2);
    await expect(llmEval.trend.getByRole("img", { name: /Case pass rate over the last 2 scored runs/ })).toBeVisible();
  });

  test("LLM-3: no committed results hides the panel", async ({ page }) => {
    const llmEval = new LlmEvalPage(page);
    await llmEval.stubLatest({
      state: "no_results",
      message: "No live LLM evaluation results are committed yet.",
      sources: SOURCES,
      configured: CONFIGURED,
      run: null,
      thresholds: [],
      domains: [],
      usage: null,
      cost_is_estimate: true,
      trend: [],
    });
    await llmEval.openAiTab();

    // Visitors see no empty panel while nothing has been evaluated.
    await expect(llmEval.panel).toHaveCount(0);
    await expect(llmEval.emptyState).toHaveCount(0);
  });

  test("LLM-4: an HTTP 500 shows an error alert with a retry", async ({ page }) => {
    const llmEval = new LlmEvalPage(page);
    await llmEval.stubLatestFailure(500);
    await llmEval.goto();

    await expect(llmEval.errorAlert).toContainText("Live LLM evaluation unavailable");
    await expect(llmEval.errorAlert.getByRole("button", { name: "Retry" })).toBeVisible();
  });

  test("LLM-5: the assistants above the panel stay in place when its code and its answer arrive", async ({ page }) => {
    const llmEval = new LlmEvalPage(page);
    await page.emulateMedia({ reducedMotion: "reduce" });
    // The answer is held, then served as synthetic results, so the panel appears when it is released.
    let markAnswerArrived!: () => void;
    let releaseAnswer!: () => void;
    const answer = {
      arrived: new Promise<void>((resolve) => (markAnswerArrived = resolve)),
      release: () => releaseAnswer(),
    };
    const answerReleased = new Promise<void>((resolve) => (releaseAnswer = resolve));
    await page.route("**/qa/llm-eval/latest", async (route) => {
      markAnswerArrived();
      await answerReleased;
      await route.fulfill({ status: 200, json: SYNTHETIC_RESULTS });
    });
    const code = await holdRequests(page, /\/LlmEvalView[^/]*$/);
    // Not "load": a browser may hold that event back until the held file has arrived.
    await page.goto("/?tab=qa-platform&subtab=ai", { waitUntil: "domcontentloaded" });
    await code.arrived;
    // The rest of the page has all its data before the first measurement.
    await expect(page.getByTestId("health-status-pill")).toContainText("Backend: HEALTHY");
    await expect(page.getByTestId("stat-total-capabilities")).toHaveText(/^\d+$/);
    await expect(page.getByTestId("stat-latest-run-stamp")).toHaveText(/^RUN-/);
    await expect(page.getByTestId("stat-total-capabilities")).not.toHaveText("…");
    // Load the declared faces directly. Firefox's document-wide fonts.ready can
    // wait for layout/load work that the intentionally held lazy module prevents.
    await page.evaluate(async () => {
      await Promise.all(Array.from(document.fonts, (font) => font.load()));
    });
    // The page and the sub-tab each open 6px too low and slide up, even with reduced motion
    // (for one frame, and a busy machine draws that frame late): measure them at rest.
    await waitForAnimationsToEnd(page.getByRole("main"));
    // Distance from the top of the page content: scrolling does not change it.
    const buttonTops = () =>
      page.locator("main").evaluate((content) =>
        ["rag-query-btn", "run-rca-btn", "run-security-audit-btn"].map((id) => {
          const button = content.querySelector(`[data-testid="${id}"]`) as HTMLElement;
          return Math.round(button.getBoundingClientRect().top - content.getBoundingClientRect().top);
        }),
      );
    await expect(llmEval.panel).toHaveCount(0);
    const before = await buttonTops();

    // A button that moves between press and release loses the click.
    code.release();
    await answer.arrived;
    await expect(llmEval.panel).toBeVisible();
    expect(await buttonTops(), "when the panel's code arrives").toEqual(before);

    answer.release();
    await expect(llmEval.verdict).toBeVisible();
    expect(await buttonTops(), "when the answer arrives").toEqual(before);
  });
});
