import { fireEvent, render, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, it } from "vitest";
import type { ApiSchema } from "../apiContract";
import { stubDialogMethods } from "../test/dialogMock";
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
  duration_recorded: true,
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

beforeEach(stubDialogMethods);

/** The run and test routes; `extra` answers a path first. */
function stubRunsBackend(
  overrides: { run?: object; testRow?: object; extra?: (path: string) => Response | undefined } = {},
) {
  const servedRun = { ...run, ...overrides.run };
  const servedRow = { ...testRow, ...overrides.testRow };
  return stubFetch((url) => {
    const path = new URL(url).pathname;
    const extra = overrides.extra?.(path);
    if (extra) return extra;
    if (path.endsWith("/qa/runs")) return jsonResponse({ total: 1, page: 1, limit: 50, total_pages: 1, runs: [servedRun] });
    if (path.endsWith("/qa/runs/RUN-1")) return jsonResponse(servedRun);
    if (path.endsWith("/qa/runs/RUN-1/tests")) return jsonResponse({ total: 1, items: [servedRow], tests: [servedRow] });
    if (path.endsWith("/qa/tests/CAP-1")) return jsonResponse(evidence);
    return jsonResponse({ detail: "not stubbed" }, 404);
  });
}

describe("RunExplorerView shows the contract's own fields", () => {
  it("warns on an unverified run, and distinguishes missing proof from a product failure", async () => {
    stubRunsBackend({
      run: {
        proof_coverage: {
          total_records: 1, stored_pass: 1, stored_fail: 0, stored_other: 0,
          runner_event_backed: 0, runner_evidence_unavailable: 1, explicit_evidence_gaps: 0,
          semantic_verified: 0, semantic_partial: 0, semantic_unavailable: 1, verified_pass: 0, pass_unverified: 1,
        },
      },
      testRow: {
        status: "FAIL", proof: { runner_event_backed: false, evidence_gap: true, semantic_status: "unavailable" },
      },
    });
    render(<RunExplorerView />);
    const row = (await screen.findByTestId("view-run-evidence-CAP-1")).closest("tr") as HTMLElement;
    expect(screen.getByTestId("run-result")).toHaveClass("badge-warning");
    expect(screen.getByTestId("run-proof-coverage")).toHaveTextContent("Semantic proof unavailable1");
    expect(row).toHaveTextContent("Evidence gap; product failure not established");
  });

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

    await screen.findByTestId("evidence-result");
    const dialog = screen.getByRole("dialog");
    expect(dialog).toHaveTextContent("File: tests/api/test_flights.py");
    expect(dialog).toHaveTextContent("Function: test_search_flights");
  });
});

describe("RunExplorerView shows only what the API stored", () => {
  it("shows a failed run as failed in the list and in the summary", async () => {
    const failedCounts = { passed: 1, failed: 2, total: 3 };
    stubRunsBackend({
      run: {
        run_id: "RUN-1",
        overall_status: "FAIL",
        status: "FAIL",
        total_tests: 3,
        passed: 1,
        failed: 2,
        pass_rate: 33.33,
        domain_breakdown: { airline: failedCounts, telecom: { passed: 0, failed: 0, total: 0 } },
        transaction_id: "",
        execution_id: "",
        quality_gate: { policy: "", passed: false, status: "NOT_RECORDED", audit_mode: "" },
        quality_gate_result: "NOT_RECORDED",
      },
      testRow: { status: "FAIL" },
    });
    render(<RunExplorerView />);

    const summary = await screen.findByTestId("run-summary-view");
    expect(screen.getByTestId("run-result")).toHaveTextContent(/^FAILED$/);
    expect(screen.getByTestId("run-result")).toHaveClass("badge-danger");
    expect(summary).toHaveTextContent("1 of 3 tests passed");
    expect(summary).toHaveTextContent("Domain Distribution (1 with tests)");
    expect(summary).toHaveTextContent("abcdef1");
    expect(summary).toHaveTextContent("1 Dec 2026");
    expect(summary).not.toHaveTextContent(/100%|Txn|Exec|Gate|NOT_RECORDED|PASSED/);

    const listed = screen.getByTestId("run-item-RUN-1");
    expect(within(listed).getByText("FAILED")).toHaveClass("badge-danger");

    const row = (await screen.findByTestId("view-run-evidence-CAP-1")).closest("tr") as HTMLElement;
    expect(within(row).getByText("FAILED")).toHaveClass("badge-danger");
    expect(summary).toHaveTextContent("Run Test Cases (showing 1 of 1)");
  });

  it("says Not recorded for the values a run did not store", async () => {
    stubRunsBackend({
      run: { commit_sha: null, environment: null, timestamp: "", duration_sec: 0, duration_formatted: "0.00s" },
    });
    render(<RunExplorerView />);

    const summary = await screen.findByTestId("run-summary-view");
    expect(summary).toHaveTextContent("Commit: Not recorded | Date: Not recorded");
    for (const label of ["Duration", "Environment"]) {
      expect(within(summary).getAllByText(label)[0]?.nextElementSibling).toHaveTextContent("Not recorded");
    }
    // Not a CI run id, so there is no CI page to link to.
    expect(screen.queryByTestId("run-ci-link")).not.toBeInTheDocument();
  });

  it("shows no result and no run count when the runs API fails", async () => {
    stubRunsBackend({ extra: () => jsonResponse({ detail: "Evidence service unavailable" }, 503) });
    render(<RunExplorerView />);

    expect(await screen.findByTestId("runs-load-error")).toHaveTextContent("Runs unavailable");
    expect(screen.getByRole("heading", { name: "Execution Runs" })).toBeInTheDocument();
    expect(screen.getByTestId("run-explorer-container")).not.toHaveTextContent(/PASS|100%/);
  });

  it("opens a test's evidence from the selected run and gives the focus back on close", async () => {
    const fetchMock = stubRunsBackend();
    render(<RunExplorerView />);

    const button = await screen.findByTestId("view-run-evidence-CAP-1");
    fireEvent.click(button);
    expect(fetchMock.mock.lastCall?.[0]).toMatch(/\/qa\/tests\/CAP-1\?run_id=RUN-1$/);
    await screen.findByTestId("evidence-result");
    fireEvent.click(screen.getByTestId("close-evidence-modal"));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(button).toHaveFocus();
  });

  async function lookUp(answer: object) {
    stubRunsBackend({ extra: (path) => (path.includes("/qa/capabilities/") ? jsonResponse(answer) : undefined) });
    render(<RunExplorerView />);
    fireEvent.change(screen.getByTestId("cap-search-input"), { target: { value: "CAP-9" } });
    fireEvent.click(screen.getByTestId("cap-search-btn"));
    return screen.findByTestId("searched-cap-details");
  }

  it("invents no result for a capability without a stored one", async () => {
    const details = await lookUp({
      capability_id: "CAP-9",
      name: "Refunds",
      status: "VERIFIED",
      capability: {},
      latest_execution: null,
    });

    expect(details).toHaveTextContent("The latest stored run has no result for this capability.");
    expect(details).toHaveTextContent("Domain: Not recorded | Layer: Not recorded | Priority: Not recorded");
    expect(details).toHaveTextContent("Source: Not recorded");
    expect(details).not.toHaveTextContent(/PASS|VERIFIED|RUN-LATEST|AIRLINE|HIGH/i);
  });

  it("shows a capability's latest stored result as it is", async () => {
    const details = await lookUp({
      capability_id: "CAP-9",
      name: "Refunds",
      status: "VERIFIED",
      capability: { domain: "airline", layer: "API", priority: "LOW", source_test: "tests/api/test_refunds.py" },
      latest_execution: { ...evidence, test_id: "CAP-1", status: "FAIL" },
    });

    expect(screen.getByTestId("cap-latest-result")).toHaveTextContent("RUN-1: FAILED");
    expect(details).toHaveTextContent("Domain: AIRLINE | Layer: API | Priority: LOW");
    fireEvent.click(screen.getByTestId("cap-latest-result"));
    expect(await screen.findByTestId("evidence-result")).toBeInTheDocument();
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

  it("selects a run or a domain with Enter or Space without scrolling the page", async () => {
    stubRunsBackend();
    render(<RunExplorerView />);
    await screen.findByTestId("domain-card-airline");

    // fireEvent answers false when the page stopped the browser's own action (Space scrolls).
    expect(fireEvent.keyDown(screen.getByTestId("run-item-RUN-1"), { key: " " })).toBe(false);
    expect(fireEvent.keyDown(screen.getByTestId("domain-card-airline"), { key: " " })).toBe(false);
    expect(screen.getByTestId("domain-card-airline")).toHaveClass("is-selected");
    expect(fireEvent.keyDown(screen.getByTestId("domain-card-airline"), { key: "Enter" })).toBe(false);
    expect(screen.getByTestId("domain-card-airline")).not.toHaveClass("is-selected");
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
