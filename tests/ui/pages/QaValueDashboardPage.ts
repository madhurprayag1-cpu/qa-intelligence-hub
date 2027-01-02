import { Locator, Page } from "@playwright/test";
import { BasePage } from "../core/BasePage";
import sampleMetrics from "../fixtures/qa-value-metrics.sample.json";
import { openQaSubTab } from "../helpers/qaNav";

/** Deterministic synthetic QA value metrics (schema_version 1). */
export const QA_VALUE_SAMPLE = sampleMetrics;

const METRICS_ROUTE = "**/qa-value-metrics.json";

/**
 * QaValueDashboardPage – Page Object for the QA Platform "QA Value" subtab.
 * The metrics file is always stubbed, so tests never depend on live CI data.
 */
export class QaValueDashboardPage extends BasePage {
  readonly qaPlatformTab: Locator;
  readonly valueSubTab: Locator;
  readonly dashboard: Locator;
  readonly errorAlert: Locator;
  readonly emptyState: Locator;
  readonly provenance: Locator;
  readonly ciRunLink: Locator;

  constructor(page: Page) {
    super(page);
    this.qaPlatformTab = this.byTestId("tab-qa-platform");
    this.valueSubTab = this.byTestId("qa-subtab-value");
    this.dashboard = this.byTestId("qa-value-dashboard");
    this.errorAlert = this.dashboard.getByRole("alert");
    this.emptyState = this.byTestId("qa-value-empty");
    this.provenance = this.byTestId("qa-value-provenance");
    this.ciRunLink = this.byTestId("qa-value-ci-run-link");
  }

  /** Serves `body` as the metrics file. */
  async stubMetrics(body: unknown = QA_VALUE_SAMPLE): Promise<void> {
    await this.page.route(METRICS_ROUTE, (route) => route.fulfill({ status: 200, json: body }));
  }

  /** Makes the metrics file request fail with `status`. */
  async stubMetricsFailure(status: number): Promise<void> {
    await this.page.route(METRICS_ROUTE, (route) =>
      route.fulfill({ status, contentType: "text/plain", body: "synthetic failure" }),
    );
  }

  /** Opens the QA platform and the QA Value subtab. Stub the file first. */
  async goto(): Promise<void> {
    await this.navigate("/");
    await this.qaPlatformTab.click();
    await openQaSubTab(this.page, "value");
    await this.waitForVisible(this.dashboard);
  }

  section(id: string): Locator {
    return this.byTestId(`qa-value-section-${id}`);
  }

  metric(id: string): Locator {
    return this.byTestId(`qa-value-metric-${id}`);
  }

  metricValue(id: string): Locator {
    return this.metric(id).getByTestId("qa-value-metric-value");
  }

  metricDetail(id: string): Locator {
    return this.metric(id).getByTestId("qa-value-metric-detail");
  }
}
