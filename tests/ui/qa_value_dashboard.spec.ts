import { expect, test } from "@playwright/test";
import { QA_VALUE_SAMPLE, QaValueDashboardPage } from "./pages/QaValueDashboardPage";

/**
 * QA Value dashboard: renders the CI-generated qa-value-metrics.json.
 * Every test stubs the file with the synthetic fixture or a failure, so
 * results never depend on live CI data.
 */
test.describe("QA Value dashboard @qa-value", () => {
  test("QAV-1: renders every section and metric from the file", async ({ page }) => {
    const qaValue = new QaValueDashboardPage(page);
    await qaValue.stubMetrics();
    await qaValue.goto();

    for (const section of QA_VALUE_SAMPLE.sections) {
      const block = qaValue.section(section.id);
      await expect(block.getByRole("heading", { level: 3, name: section.title })).toBeVisible();
      await expect(block.getByRole("listitem")).toHaveCount(section.metrics.length);
      for (const metric of section.metrics.filter((m) => m.status === "ok")) {
        await expect(qaValue.metric(metric.id)).toContainText(metric.label);
        await expect(qaValue.metricValue(metric.id)).toHaveText(metric.display);
        await expect(qaValue.metric(metric.id)).toContainText(metric.source);
      }
    }
    // Sections are landmarks named by their heading.
    await expect(page.getByRole("region", { name: "Test reliability" })).toBeVisible();
  });

  test("QAV-2: header shows generation time, window and CI run link", async ({ page }) => {
    const qaValue = new QaValueDashboardPage(page);
    await qaValue.stubMetrics();
    await qaValue.goto();

    await expect(qaValue.provenance).toContainText("2026-01-15 09:30 UTC");
    await expect(qaValue.provenance).toContainText("last 30 days");
    await expect(qaValue.ciRunLink).toHaveAttribute("href", QA_VALUE_SAMPLE.source.ci_run_url);
    await expect(qaValue.ciRunLink).toHaveText("CI run #1000001 (0123456)");
  });

  test("QAV-3: a not-available metric shows N/A and the reason", async ({ page }) => {
    const qaValue = new QaValueDashboardPage(page);
    await qaValue.stubMetrics();
    await qaValue.goto();

    await expect(qaValue.metric("mutation_score")).toHaveAttribute("data-status", "na");
    await expect(qaValue.metricValue("mutation_score")).toHaveText("N/A");
    await expect(qaValue.metricDetail("mutation_score")).toContainText("no mutation run in the window");
  });

  test("QAV-4: an HTTP 500 shows an error alert", async ({ page }) => {
    const qaValue = new QaValueDashboardPage(page);
    await qaValue.stubMetricsFailure(500);
    await qaValue.goto();

    await expect(qaValue.errorAlert).toContainText("HTTP 500");
    await expect(qaValue.section("reliability")).toHaveCount(0);
  });

  test("QAV-5: an unsupported schema_version shows an error alert", async ({ page }) => {
    const qaValue = new QaValueDashboardPage(page);
    await qaValue.stubMetrics({ ...QA_VALUE_SAMPLE, schema_version: 2 });
    await qaValue.goto();

    await expect(qaValue.errorAlert).toContainText("schema_version");
    await expect(qaValue.section("reliability")).toHaveCount(0);
  });

  test("QAV-6: a file with no sections shows the empty state", async ({ page }) => {
    const qaValue = new QaValueDashboardPage(page);
    await qaValue.stubMetrics({ ...QA_VALUE_SAMPLE, sections: [] });
    await qaValue.goto();

    await expect(qaValue.emptyState).toBeVisible();
  });

  test("QAV-7: an older file's build counts are not shown as deploys", async ({ page }) => {
    const old = { unit: "per_week", status: "ok", source: "synthetic", detail: "synthetic" };
    const qaValue = new QaValueDashboardPage(page);
    await qaValue.stubMetrics({
      ...QA_VALUE_SAMPLE,
      sections: [
        {
          id: "delivery",
          title: "Delivery (DORA)",
          description: "synthetic",
          metrics: [
            { ...old, id: "deploy_frequency", label: "Production deploys per week", value: 12.5, display: "12.5/week" },
            { ...old, id: "change_failure_rate", label: "Change failure rate", value: 40, display: "40%" },
          ],
        },
      ],
    });
    await qaValue.goto();

    await expect(qaValue.metric("deploy_frequency")).toContainText("Production builds per week");
    await expect(qaValue.metricValue("change_failure_rate")).toHaveText("N/A");
    await expect(qaValue.section("delivery")).not.toContainText("deploys per week");
  });
});
