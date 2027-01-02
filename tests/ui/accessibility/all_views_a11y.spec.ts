import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";
import { expectNoNewA11yViolations, WCAG_TAGS } from "../fixtures/accessibility";
import { ALL_VIEWS, expectTheme, openEcommerceCatalog, openRunExplorer, openTelecomPlans, openView } from "./a11y_journeys";

/** Visible form fields that are under 24px high, by test id or id. */
async function smallFields(page: Page): Promise<string[]> {
  return page.locator("main").locator("input, select, textarea").evaluateAll((fields) =>
    fields
      .filter((field) => field.getClientRects().length > 0 && field.getBoundingClientRect().height < 24)
      .map((field) => (field as HTMLElement).dataset.testid ?? field.id),
  );
}

/**
 * Every view of the app as it opens, scanned with axe-core (WCAG 2.0, 2.1 and
 * 2.2, levels A and AA) on a phone and a desktop width, in both themes.
 * Deeper states of the key journeys are scanned in key_journeys_a11y.spec.ts
 * and light_theme_a11y.spec.ts.
 */
for (const theme of ["dark", "light"] as const) {
  for (const width of [360, 1280]) {
    test.describe(`Accessibility: every view, ${theme} theme at ${width}px @a11y`, () => {
      test.use({ colorScheme: theme, reducedMotion: "reduce", viewport: { width, height: 900 } });

      for (const view of ALL_VIEWS) {
        test(`A11Y-ALL: ${view.name}, ${theme}, ${width}px`, async ({ page }, testInfo) => {
          await openView(page, view);
          await expectTheme(page, theme);
          await expectNoNewA11yViolations(page, testInfo, `all-${theme}-${width}-${view.name}`);
          // axe accepts a small field with free space around it; the app's own fields are all large enough.
          expect(await smallFields(page), "fields under 24px high").toEqual([]);
        });
      }
    });
  }
}

const openNamed = (name: string) => (page: Page) => openView(page, ALL_VIEWS.find((view) => view.name === name)!);

/** A step that opens a view, an answer that the view needs, and what is on screen only after that answer. */
/** The panel is left out while no evaluation result exists, so its view is tested with a synthetic result. */
const SYNTHETIC_LLM_RESULT = {
  state: "results",
  message: "Latest run from .qa/live-llm-eval-report.json.",
  sources: { config_file: ".qa/live-llm-eval.json", report_file: ".qa/live-llm-eval-report.json", history_file: null },
  thresholds_from: "report",
  configured: { provider: "gemini", model: "gemini-3.1-flash-lite", budget_usd: 0.25, min_case_pass_rate: 0.8, domain_thresholds: { airline: 0.7 } },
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
  domains: [{ name: "airline", cases: 6, passed_cases: 6, pass_rate: 1, threshold: 0.7, passed: true }],
  usage: null,
  cost_is_estimate: true,
  trend: [],
};

const DELAYED: { name: string; open: (page: Page) => Promise<void>; answer: RegExp; content: string; readinessError?: RegExp; stub?: { url: string; body: unknown } }[] = [
  { name: "flights", open: openNamed("flights"), answer: /\/airports$/, content: "#origin-select option" },
  { name: "QA overview", open: openNamed("QA overview"), answer: /\/qa\/evidence\/latest/, content: '[data-testid="stat-latest-run-stamp"]' },
  { name: "QA ai", open: async (page) => { await openNamed("QA ai")(page); await page.locator('[data-testid="llm-eval-panel"]').waitFor(); }, answer: /\/LlmEvalView[^/]*$/, content: '[data-testid="llm-eval-panel"]', stub: { url: "**/qa/llm-eval/latest", body: SYNTHETIC_LLM_RESULT } },
  { name: "QA runner", open: openNamed("QA runner"), answer: /\/qa\/layers$/, content: "#test-runner-layer option + option" },
  { name: "QA catalog", open: openNamed("QA catalog"), answer: /\/qa\/catalog\?/, content: ".qpv-catalog-table-wrap .qpv-table-row" },
  { name: "QA value", open: openNamed("QA value"), answer: /\/QaValueDashboardView[^/]*$/, content: '[data-testid^="qa-value-section-"]' },
  { name: "e-commerce journey", open: openEcommerceCatalog, answer: /\/ecommerce\/products/, content: '[data-testid^="product-card-"]' },
  { name: "telecom journey", open: openTelecomPlans, answer: /\/telecom\/plans/, content: '[data-testid^="plan-card-"]' },
  { name: "run explorer journey", open: (page) => openRunExplorer(page, 2000), answer: /\/qa\/runs\/[^/]+\/tests/, content: '[data-testid^="view-run-evidence-"]', readinessError: /locator\.waitFor: Timeout 2000ms exceeded[\s\S]*view-run-evidence-/i },
];

test.describe("Accessibility: a view is open only when its content has arrived @a11y", () => {
  for (const { name, open, answer, content, readinessError, stub } of DELAYED) {
    test(`A11Y-READY: ${name} waits for a slow answer`, async ({ page }) => {
      if (stub) await page.route(stub.url, (route) => route.fulfill({ status: 200, json: stub.body }));
      let release = () => {};
      const released = new Promise<void>((resolve) => (release = resolve));
      await page.route(answer, async (route) => {
        await released;
        await route.continue();
      });
      // Held answers must time out without scanning; Run Explorer limits only its evidence wait to 2s.
      if (!readinessError) page.setDefaultTimeout(2000);
      const asked = page.waitForRequest(answer, { timeout: 15000 });
      const stillWaiting = expect(open(page), "the step ended before the content arrived").rejects.toThrow(readinessError ?? /timeout|toHaveCount/i);
      await asked;
      await stillWaiting;
      await expect(page.locator(content)).toHaveCount(0);
      release();
      await expect(page.locator(content).first()).toBeAttached();
    });
  }
});

test("A11Y-TAGS: the scan includes the WCAG 2.2 target size rule @a11y", async ({ page }) => {
  await page.setContent(`
    <html lang="en"><head><title>Small targets</title></head><body><main>
      <button style="width: 12px; height: 12px; padding: 0" aria-label="One"></button><button
        style="width: 12px; height: 12px; padding: 0" aria-label="Two"></button>
    </main></body></html>`);
  const { violations } = await new AxeBuilder({ page }).withTags(WCAG_TAGS).analyze();
  expect(violations.map((violation) => violation.id)).toContain("target-size");
});
