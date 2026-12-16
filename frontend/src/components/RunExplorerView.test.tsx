import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import type { ApiSchema } from "../apiContract";
import { jsonResponse, stubFetch } from "../test/fetchMock";
import { expectScopedViewStyles, readSource } from "../test/styleHygiene";
import { RunExplorerView } from "./RunExplorerView";

const counts = { passed: 1, failed: 0, total: 1 };

const run = {
  run_id: "RUN-1",
  blocked: 0,
  branch: "main",
  commit_sha: "abcdef1234567",
  domain_breakdown: { airline: counts },
  domains: { airline: counts },
  domains_executed: ["airline"],
  duration_formatted: "12.50s",
  duration_sec: 12.5,
  duration_seconds: 12.5,
  end_time: "2026-12-01T00:00:12Z",
  environment: "ci",
  evidence_available: true,
  evidence_status: "VERIFIED",
  execution_id: "EXEC-1",
  failed: 0,
  failed_tests: 0,
  layer_breakdown: { API: counts },
  layers: { API: counts },
  layers_executed: ["API"],
  overall_status: "PASS",
  pass_rate: 100,
  passed: 1,
  passed_tests: 1,
  quality_gate: { audit_mode: "strict", passed: true, policy: "PRODUCTION_STRICT", status: "PASSED" },
  quality_gate_result: "PASSED",
  skipped: 0,
  skipped_tests: 0,
  start_time: "2026-12-01T00:00:00Z",
  status: "PASS",
  timestamp: "2026-12-01T00:00:12Z",
  total_capabilities: 1,
  total_tests: 1,
  transaction_id: "TXN-1",
} satisfies ApiSchema<"QaRunSummary">;

// Exactly the contract's fields: no duration_formatted on a test row.
const testRow = {
  capability_id: "CAP-1",
  test_id: "CAP-1",
  test_name: "Search flights",
  domain: "airline",
  layer: "API",
  feature: "search",
  priority: "HIGH",
  status: "PASSED",
  source_test: "tests/api/test_flights.py",
  duration_ms: 1250,
  duration_sec: 1.25,
  run_id: "RUN-1",
  timestamp: "2026-12-01T00:00:01Z",
  evidence_available: true,
} satisfies ApiSchema<"QaTestSummary">;

const evidence = {
  actual_result: null,
  assertions: [],
  capability_id: "CAP-1",
  commit_sha: "abcdef1234567",
  defect_association: null,
  domain: "airline",
  duration_ms: 1250,
  duration_sec: 1.25,
  endpoint: "/flights",
  environment: "ci",
  evidence_artifact: "reports/evidence/CAP-1.json",
  execution_id: "EXEC-1",
  expected_result: null,
  failure_reason: null,
  feature: "search",
  http_method: "GET",
  layer: "API",
  preconditions: null,
  priority: "HIGH",
  response_status: 200,
  response_validation: "schema ok",
  run_id: "RUN-1",
  sensitive_data_masked: true,
  source_file: "tests/api/test_flights.py",
  source_function: "test_search_flights",
  status: "PASS",
  test_id: "CAP-1",
  test_name: "Search flights",
  timestamp: "2026-12-01T00:00:01Z",
} satisfies ApiSchema<"QaTestEvidence">;

function stubRunsBackend() {
  return stubFetch((url) => {
    const path = new URL(url).pathname;
    if (path.endsWith("/qa/runs")) return jsonResponse({ total: 1, page: 1, limit: 50, total_pages: 1, runs: [run] });
    if (path.endsWith("/qa/runs/RUN-1")) return jsonResponse(run);
    if (path.endsWith("/qa/runs/RUN-1/tests")) return jsonResponse({ total: 1, items: [testRow], tests: [testRow] });
    if (path.endsWith("/qa/tests/CAP-1")) return jsonResponse(evidence);
    return jsonResponse({ detail: "not stubbed" }, 404);
  });
}

describe("RunExplorerView shows the contract's own fields", () => {
  it("formats each test's duration from duration_ms", async () => {
    stubRunsBackend();
    render(<RunExplorerView />);

    const button = await screen.findByTestId("view-run-evidence-CAP-1");
    const row = button.closest("tr") as HTMLElement;
    expect(within(row).getByText("1.25 s")).toBeInTheDocument();
  });

  it("shows the evidence's source file and source_function", async () => {
    stubRunsBackend();
    render(<RunExplorerView />);

    fireEvent.click(await screen.findByTestId("view-run-evidence-CAP-1"));

    expect(await screen.findByText("tests/api/test_flights.py::test_search_flights")).toBeInTheDocument();
  });
});

describe("RunExplorerView styles (P3-1)", () => {
  it("keeps its styles in RunExplorerView.css, scoped to the view", () => {
    expectScopedViewStyles({
      source: readSource(import.meta.url, "./RunExplorerView.tsx"),
      css: readSource(import.meta.url, "./RunExplorerView.css"),
      rootClass: "run-explorer-container",
      prefix: "rx",
    });
  });

  it("collapses its multi-column grids to one column on a phone", () => {
    // The shell's phone rules (index.css) match inline grids by their style
    // attribute only; class-based grids need their own 640px rule, or the view
    // is wider than a phone screen (nightly mobile-chrome run 49825107893).
    const css = readSource(import.meta.url, "./RunExplorerView.css").replace(/\/\*[\s\S]*?\*\//g, "");
    const start = css.indexOf("@media (max-width: 640px)");
    expect(start).toBeGreaterThanOrEqual(0);
    const phone = css.slice(start);
    for (const grid of ["rx-main-grid", "rx-domain-grid", "rx-stats-strip"]) {
      expect(phone).toMatch(new RegExp(`\\.${grid}[^{]*\\{[^}]*grid-template-columns: minmax\\(0, 1fr\\)`));
    }
  });

  it("marks the selected run and domain with a class instead of inline colours", async () => {
    stubRunsBackend();
    render(<RunExplorerView />);

    const runItem = await screen.findByTestId("run-item-RUN-1");
    expect(runItem).toHaveClass("rx-select-card", "is-selected", "active-run-item");
    expect(runItem).not.toHaveAttribute("style");

    const domainCard = await screen.findByTestId("domain-card-airline");
    expect(domainCard).toHaveClass("rx-select-card", "rx-domain-card");
    expect(domainCard).not.toHaveClass("is-selected");
    fireEvent.click(domainCard);
    expect(domainCard).toHaveClass("is-selected");
    fireEvent.click(domainCard);
    expect(domainCard).not.toHaveClass("is-selected");
  });

  it("shows zero failures in the muted colour class", async () => {
    stubRunsBackend();
    render(<RunExplorerView />);

    const summary = await screen.findByTestId("run-summary-view");
    const failed = within(summary).getByText("Failed").nextElementSibling as HTMLElement;
    expect(failed).toHaveTextContent("0");
    expect(failed).toHaveClass("rx-stat-value", "rx-text-muted");
    expect(failed).not.toHaveClass("rx-text-danger");
  });
});
