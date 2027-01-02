import { Locator, Page } from "@playwright/test";
import { BasePage } from "../core/BasePage";
import { openQaSubTab } from "../helpers/qaNav";

const LATEST_ROUTE = "**/qa/llm-eval/latest";

/**
 * LlmEvalPage – Page Object for the "Live LLM evaluation" panel on the QA
 * Platform's AI sub-tab (GET /qa/llm-eval/latest).
 */
export class LlmEvalPage extends BasePage {
  readonly qaPlatformTab: Locator;
  readonly aiSubTab: Locator;
  readonly panel: Locator;
  readonly verdict: Locator;
  readonly emptyState: Locator;
  readonly configured: Locator;
  readonly domains: Locator;
  readonly thresholds: Locator;
  readonly trend: Locator;
  readonly errorAlert: Locator;
  readonly model: Locator;
  readonly cost: Locator;

  constructor(page: Page) {
    super(page);
    this.qaPlatformTab = this.byTestId("tab-qa-platform");
    this.aiSubTab = this.byTestId("qa-subtab-ai");
    this.panel = this.byTestId("llm-eval-panel");
    this.verdict = this.byTestId("llm-eval-verdict");
    this.emptyState = this.byTestId("llm-eval-empty");
    this.configured = this.byTestId("llm-eval-configured");
    this.domains = this.byTestId("llm-eval-domains");
    this.thresholds = this.byTestId("llm-eval-thresholds");
    this.trend = this.byTestId("llm-eval-trend");
    this.errorAlert = this.byTestId("llm-eval-error");
    this.model = this.byTestId("llm-eval-model");
    this.cost = this.byTestId("llm-eval-cost");
  }

  /** Serves `body` as the API answer. */
  async stubLatest(body: unknown): Promise<void> {
    await this.page.route(LATEST_ROUTE, (route) => route.fulfill({ status: 200, json: body }));
  }

  /** Makes the API request fail with `status`. */
  async stubLatestFailure(status: number): Promise<void> {
    await this.page.route(LATEST_ROUTE, (route) =>
      route.fulfill({ status, json: { detail: "synthetic failure" } }),
    );
  }

  /** Opens the QA platform and its AI sub-tab, where the panel lives, and waits for the results request. */
  async openAiTab(): Promise<void> {
    await this.navigate("/");
    await this.qaPlatformTab.click();
    const answered = this.page.waitForResponse(LATEST_ROUTE);
    await openQaSubTab(this.page, "ai");
    await answered;
  }

  /** Opens the AI sub-tab and waits until the panel is visible. */
  async goto(): Promise<void> {
    await this.openAiTab();
    await this.waitForVisible(this.panel);
  }

  domainRow(name: string): Locator {
    return this.byTestId(`llm-eval-domain-${name}`);
  }
}
