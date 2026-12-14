import { render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import type { QaValueMetrics } from "../types";
import { jsonResponse, stubFetch } from "../test/fetchMock";
import { QaValueDashboardView } from "./QaValueDashboardView";

function buildMetrics(overrides: Partial<QaValueMetrics> = {}): QaValueMetrics {
  return {
    schema_version: 1,
    generated_at: "2026-12-01T08:30:45Z",
    repository: "owner/qa-intelligence-hub",
    window_days: 30,
    source: {
      ci_run_id: "4242",
      ci_run_url: "https://github.com/owner/qa-intelligence-hub/actions/runs/4242",
      revision: "abcdef1234567890",
    },
    sections: [
      {
        id: "delivery",
        title: "Delivery",
        description: "How fast changes ship.",
        metrics: [
          {
            id: "merged_prs",
            label: "Merged PRs",
            value: 12,
            unit: "count",
            display: "12",
            status: "ok",
            source: "GitHub pull requests",
            detail: "Merged into main",
          },
          {
            id: "mttr",
            label: "Mean time to repair",
            value: null,
            unit: "hours",
            display: "",
            status: "na",
            source: "GitHub Actions",
            detail: "no failed runs in window",
          },
        ],
      },
    ],
    ...overrides,
  };
}

describe("QaValueDashboardView", () => {
  it("shows a loading status until the metrics arrive", async () => {
    stubFetch(() => jsonResponse(buildMetrics()));

    render(<QaValueDashboardView />);

    expect(screen.getByRole("status")).toHaveTextContent("Loading QA value metrics…");
    expect(await screen.findByRole("heading", { name: "Delivery" })).toBeInTheDocument();
    expect(screen.queryByTestId("qa-value-loading")).not.toBeInTheDocument();
  });

  it("renders each section and metric from the file", async () => {
    stubFetch(() => jsonResponse(buildMetrics()));

    render(<QaValueDashboardView />);

    const section = await screen.findByRole("region", { name: "Delivery" });
    expect(within(section).getByText("How fast changes ship.")).toBeInTheDocument();

    const merged = within(section).getByTestId("qa-value-metric-merged_prs");
    expect(merged).toHaveAttribute("data-status", "ok");
    expect(within(merged).getByTestId("qa-value-metric-value")).toHaveTextContent("12");
    expect(within(merged).getByTestId("qa-value-metric-source")).toHaveTextContent(
      "Source: GitHub pull requests",
    );
  });

  it("labels unavailable metrics as N/A with the reason", async () => {
    stubFetch(() => jsonResponse(buildMetrics()));

    render(<QaValueDashboardView />);

    const mttr = await screen.findByTestId("qa-value-metric-mttr");
    expect(mttr).toHaveAttribute("data-status", "na");
    expect(within(mttr).getByTestId("qa-value-metric-value")).toHaveTextContent("N/A");
    expect(within(mttr).getByTestId("qa-value-metric-detail")).toHaveTextContent(
      "Not available: no failed runs in window",
    );
  });

  it("shows provenance with a UTC timestamp and a link to the CI run", async () => {
    stubFetch(() => jsonResponse(buildMetrics()));

    render(<QaValueDashboardView />);

    const provenance = await screen.findByTestId("qa-value-provenance");
    expect(provenance).toHaveTextContent("Generated 2026-12-01 08:30 UTC");
    expect(provenance).toHaveTextContent("last 30 days · owner/qa-intelligence-hub");

    const link = within(provenance).getByRole("link", { name: "CI run #4242 (abcdef1)" });
    expect(link).toHaveAttribute("href", "https://github.com/owner/qa-intelligence-hub/actions/runs/4242");
    expect(link).toHaveAttribute("target", "_blank");
    expect(link).toHaveAttribute("rel", "noopener noreferrer");
  });

  it("never renders a non-https CI link and falls back to the revision", async () => {
    stubFetch(() =>
      jsonResponse(
        buildMetrics({
          source: { ci_run_id: "1", ci_run_url: "javascript:alert(1)", revision: "1234567890abc" },
        }),
      ),
    );

    render(<QaValueDashboardView />);

    const provenance = await screen.findByTestId("qa-value-provenance");
    expect(within(provenance).queryByRole("link")).not.toBeInTheDocument();
    expect(provenance).toHaveTextContent("revision 1234567");
  });

  it("shows an empty state when no sections were collected", async () => {
    stubFetch(() => jsonResponse(buildMetrics({ sections: [] })));

    render(<QaValueDashboardView />);

    expect(await screen.findByTestId("qa-value-empty")).toHaveTextContent(
      "No QA value metrics have been collected yet.",
    );
  });

  it("shows an error alert when the file cannot be loaded", async () => {
    stubFetch(() => jsonResponse({}, 500));

    render(<QaValueDashboardView />);

    expect(await screen.findByRole("alert")).toHaveTextContent("Failed to load QA value metrics (HTTP 500)");
    expect(screen.queryByTestId("qa-value-loading")).not.toBeInTheDocument();
  });
});
