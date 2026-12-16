import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { jsonResponse, requestUrl, stubFetch } from "../test/fetchMock";
import { expectScopedViewStyles, readSource } from "../test/styleHygiene";
import { TestExplorerView } from "./TestExplorerView";
import { at } from "../test/at";

function item(id: string) {
  return {
    capability_id: id,
    test_id: id,
    test_name: `Test ${id}`,
    domain: "airline",
    layer: "API",
    feature: "f",
    priority: "HIGH",
    status: "PASSED",
    source_test: "tests/x.py",
    duration_ms: 5,
    run_id: "RUN-1",
    execution_timestamp: "2026-12-01T00:00:00Z",
    evidence_available: true,
  };
}

function list(...ids: string[]) {
  return { total: ids.length, passed: ids.length, failed: 0, skipped: 0, blocked: 0, items: ids.map(item) };
}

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
};

function searchOf(url: string): string | null {
  return new URL(url).searchParams.get("search");
}

describe("TestExplorerView", () => {
  it("shows the API error with a retry instead of an empty list, and retry recovers", async () => {
    let calls = 0;
    stubFetch(() => {
      calls += 1;
      return calls === 1 ? jsonResponse({ detail: "Evidence service unavailable" }, 503) : jsonResponse(list("CAP-1"));
    });

    render(<TestExplorerView />);

    expect(await screen.findByTestId("test-explorer-unavailable")).toBeInTheDocument();
    expect(screen.getByTestId("test-explorer-error")).toHaveTextContent(
      "Failed to fetch QA tests: Evidence service unavailable",
    );
    expect(screen.queryByTestId("test-empty-state")).not.toBeInTheDocument();

    fireEvent.click(screen.getByTestId("test-explorer-retry"));

    expect(await screen.findByTestId("test-row-CAP-1")).toBeInTheDocument();
    expect(screen.queryByTestId("test-explorer-error")).not.toBeInTheDocument();
  });

  it("debounces typing into one search request", async () => {
    const fetchMock = stubFetch((url) => jsonResponse(searchOf(url) === "abc" ? list("CAP-ABC") : list("CAP-ALL")));

    render(<TestExplorerView />);
    await screen.findByTestId("test-row-CAP-ALL");

    const input = screen.getByTestId("test-search-input");
    fireEvent.change(input, { target: { value: "a" } });
    fireEvent.change(input, { target: { value: "ab" } });
    fireEvent.change(input, { target: { value: "abc" } });

    expect(await screen.findByTestId("test-row-CAP-ABC")).toBeInTheDocument();
    const searches = fetchMock.mock.calls.map(([url]) => searchOf(requestUrl(url)));
    expect(searches).toEqual([null, "abc"]);
  });

  it("ignores a slow, older response that arrives after a newer one", async () => {
    const pending: Array<{ url: string; resolve: (r: Response) => void }> = [];
    stubFetch(
      (url, init) =>
        new Promise<Response>((resolve, reject) => {
          pending.push({ url, resolve });
          init?.signal?.addEventListener("abort", () => reject(new DOMException("Aborted", "AbortError")));
        }),
    );

    render(<TestExplorerView />);
    await waitFor(() => expect(pending).toHaveLength(1));

    // Switch the status filter while the first request is still open.
    fireEvent.click(screen.getByTestId("filter-status-passed"));
    await waitFor(() => expect(pending).toHaveLength(2));

    at(pending, 1).resolve(jsonResponse(list("CAP-NEW")));
    expect(await screen.findByTestId("test-row-CAP-NEW")).toBeInTheDocument();

    // The superseded request was aborted; even a late answer must not show.
    at(pending, 0).resolve(jsonResponse(list("CAP-OLD")));
    await new Promise((r) => setTimeout(r, 20));
    expect(screen.queryByTestId("test-row-CAP-OLD")).not.toBeInTheDocument();
    expect(screen.getByTestId("test-row-CAP-NEW")).toBeInTheDocument();
  });
});

describe("TestExplorerView shows the contract's own fields", () => {

  function stubBackend() {
    stubFetch((url) =>
      new URL(url).pathname.endsWith("/qa/tests/CAP-1")
        ? jsonResponse(evidence)
        : jsonResponse({ ...list("CAP-1"), items: [{ ...item("CAP-1"), duration_ms: 1250 }] }),
    );
  }

  it("formats a row's duration from duration_ms", async () => {
    stubBackend();
    render(<TestExplorerView />);

    const row = await screen.findByTestId("test-row-CAP-1");
    expect(row).toHaveTextContent("1.25 s");
  });

  it("fills the evidence modal from duration_ms, source_function, evidence_artifact and the request line", async () => {
    stubBackend();
    render(<TestExplorerView />);

    fireEvent.click(await screen.findByTestId("view-evidence-btn-CAP-1"));
    const modal = await screen.findByTestId("test-evidence-modal");

    await waitFor(() => expect(modal).toHaveTextContent("Function: test_search_flights"));
    expect(modal).toHaveTextContent("1.25 s");
    expect(modal).toHaveTextContent("Artifact: reports/evidence/CAP-1.json");
    expect(modal).toHaveTextContent("Request: GET /flights");
  });
});

describe("TestExplorerView styles (P3-1)", () => {
  it("keeps its styles in TestExplorerView.css, scoped to the view", () => {
    expectScopedViewStyles({
      source: readSource(import.meta.url, "./TestExplorerView.tsx"),
      css: readSource(import.meta.url, "./TestExplorerView.css"),
      rootClass: "test-explorer-container",
      prefix: "tx",
    });
  });

  it("collapses its multi-column grids to one column on a phone", () => {
    // The shell's phone rules (index.css) match inline grids by their style
    // attribute only; class-based grids need their own 640px rule, or the view
    // is wider than a phone screen (nightly mobile-chrome run 49825107893).
    const css = readSource(import.meta.url, "./TestExplorerView.css").replace(/\/\*[\s\S]*?\*\//g, "");
    const start = css.indexOf("@media (max-width: 640px)");
    expect(start).toBeGreaterThanOrEqual(0);
    const phone = css.slice(start);
    for (const grid of ["tx-assertion-values", "tx-evidence-meta-grid"]) {
      expect(phone).toMatch(new RegExp(`\\.${grid}[^{]*\\{[^}]*grid-template-columns: minmax\\(0, 1fr\\)`));
    }
  });

  it("picks state colours with classes: failed count, priority, failed assertion", async () => {
    const assertion = (name: string, status: string) => ({
      assertion_index: 0,
      name,
      status,
      expected: "200",
      actual: status === "PASS" ? "200" : "500",
    });
    stubFetch((url) =>
      new URL(url).pathname.endsWith("/qa/tests/CAP-1")
        ? jsonResponse({
            ...evidence,
            status: "FAIL",
            assertions: [assertion("status ok", "PASS"), assertion("body ok", "FAIL")],
          })
        : jsonResponse({ ...list("CAP-1"), failed: 2, items: [{ ...item("CAP-1"), priority: "CRITICAL" }] }),
    );
    render(<TestExplorerView />);

    const row = await screen.findByTestId("test-row-CAP-1");
    expect(row).toHaveClass("tx-clickable");
    expect(screen.getByText("CRITICAL")).toHaveClass("tx-status-text", "tx-text-danger");
    const failedValue = screen.getByText("Failed Tests").nextElementSibling as HTMLElement;
    expect(failedValue).toHaveTextContent("2");
    expect(failedValue).toHaveClass("stat-value", "tx-text-danger");

    fireEvent.click(await screen.findByTestId("view-evidence-btn-CAP-1"));
    const failing = await screen.findByTestId("assertion-item-1");
    expect(failing).toHaveClass("tx-assertion", "is-fail");
    expect(screen.getByTestId("assertion-item-0")).toHaveClass("tx-assertion", "is-pass");
    expect(failing.querySelectorAll("pre")[1]).toHaveClass("tx-value-block", "is-fail");
    const statusValue = within(screen.getByTestId("test-evidence-modal")).getByText("Status").nextElementSibling;
    expect(statusValue).toHaveTextContent("FAILED");
    expect(statusValue).toHaveClass("tx-fw-700", "tx-text-danger");
  });
});
