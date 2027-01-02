import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it } from "vitest";
import { stubDialogMethods } from "../test/dialogMock";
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
};

beforeEach(stubDialogMethods);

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

  it("shows exact run-wide proof counts separately and never colors an unverified runner pass green", async () => {
    stubFetch(() => jsonResponse({
      ...list("CAP-1"),
      proof_coverage: {
        total_records: 6230, stored_pass: 6200, stored_fail: 20, stored_other: 10,
        runner_event_backed: 6000, runner_evidence_unavailable: 230, explicit_evidence_gaps: 7,
        semantic_verified: 0, semantic_partial: 20, semantic_unavailable: 6210,
        verified_pass: 0, pass_unverified: 6200,
      },
      items: [{ ...item("CAP-1"), proof: { runner_event_backed: true, evidence_gap: false, semantic_status: "partial" } }],
    }));
    render(<TestExplorerView />);
    const proof = await screen.findByTestId("run-proof-coverage");
    expect(proof).toHaveTextContent("6000 / 6230");
    expect(proof).toHaveTextContent("Independently verified semantic proof0");
    expect(proof).toHaveTextContent("Partial semantic proof20");
    expect(screen.getByTestId("test-status-CAP-1")).toHaveClass("badge-warning");
    expect(screen.getByTestId("test-row-CAP-1")).toHaveTextContent("Stored runner · partial proof");
  });

  it("opens evidence from the exact stored run of the row", async () => {
    const mock = stubFetch((url) =>
      new URL(url).pathname.endsWith("/qa/tests/CAP-1") ? jsonResponse(evidence) : jsonResponse(list("CAP-1")),
    );
    render(<TestExplorerView />);
    fireEvent.click(await screen.findByTestId("view-evidence-btn-CAP-1"));
    await screen.findByTestId("evidence-result");
    expect(requestUrl(mock.mock.lastCall![0])).toContain("/qa/tests/CAP-1?run_id=RUN-1");
  });

  it("shows legacy runner PASS as proof unavailable rather than green", async () => {
    stubFetch(() => jsonResponse(list("CAP-1")));
    render(<TestExplorerView />);
    expect(await screen.findByTestId("test-status-CAP-1")).toHaveClass("badge-warning");
    expect(screen.getByTestId("test-row-CAP-1")).toHaveTextContent("proof unverified");
    expect(screen.getByTestId("run-proof-unavailable")).toBeInTheDocument();
  });

  it("filters from a summary card with Space, without scrolling the page", async () => {
    const fetchMock = stubFetch(() => jsonResponse(list("CAP-1")));
    render(<TestExplorerView />);
    await screen.findByTestId("test-row-CAP-1");

    for (const [label, status] of [
      ["Passed Tests", "PASSED"],
      ["Failed Tests", "FAILED"],
      ["Skipped / Blocked", "SKIPPED"],
      ["Stored Test Results", "ALL"],
    ] as const) {
      const card = screen.getByRole("button", { name: new RegExp(`^${label}`) });
      expect(fireEvent.keyDown(card, { key: " " })).toBe(false);
      await waitFor(() => expect(requestUrl(fetchMock.mock.lastCall![0])).toContain(`status=${status}`));
    }
  });

  it("names the airline and healthcare filter options as inspired by NDC and FHIR", async () => {
    stubFetch(() => jsonResponse(list("CAP-1")));

    render(<TestExplorerView />);
    await screen.findByTestId("test-row-CAP-1");

    const options = screen.getByTestId<HTMLSelectElement>("filter-domain-select").options;
    expect(Array.from(options, (option) => option.text)).toEqual([
      "All Domains",
      "Airline (NDC-inspired)",
      "Healthcare (FHIR-inspired)",
      "FinTech (Ledger)",
      "E-Commerce (Retail)",
      "Telecom (5G/BSS)",
      "Platform Core",
    ]);
  });

  it("names the assistant layer as what it is", async () => {
    stubFetch(() => jsonResponse(list("CAP-1")));
    render(<TestExplorerView />);
    await screen.findByTestId("test-row-CAP-1");

    const options = within(screen.getByTestId("filter-layer-select")).getAllByRole<HTMLOptionElement>("option");
    expect(options.find((option) => option.value === "AGENTS")).toHaveTextContent("Assistant checks");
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

  it("fills the evidence dialog from duration_ms, source_function, evidence_artifact and the request line", async () => {
    stubBackend();
    render(<TestExplorerView />);

    fireEvent.click(await screen.findByTestId("view-evidence-btn-CAP-1"));
    const modal = await screen.findByTestId("test-evidence-modal");

    await waitFor(() => expect(modal).toHaveTextContent("Function: test_search_flights"));
    expect(modal).toHaveTextContent("1.25 s");
    expect(modal).toHaveTextContent("Evidence reference: reports/evidence/CAP-1.json");
    expect(modal).toHaveTextContent("Request: GET /flights");
  });
});

describe("TestExplorerView shows only what the API stored", () => {
  /** The four summary cards, by label. */
  function cardValues() {
    return ["Stored Test Results", "Passed Tests", "Failed Tests", "Skipped / Blocked"].map(
      (label) => screen.getByText(label).nextElementSibling?.textContent,
    );
  }

  const freshness = {
    status: "HISTORICAL_REVISION",
    snapshot_commit_sha: "abcdef1234567",
    serving_commit_sha: "1234567abcdef",
    snapshot_timestamp: "2026-12-01T00:00:00Z",
    message: "Stored results.",
  };

  it("names the stored run, its commit and its date, and makes no claim of its own", async () => {
    stubFetch(() =>
      jsonResponse({
        ...list("CAP-1"),
        run_id: "RUN-CI-42-ABCDEF12",
        evidence_freshness: freshness,
        passed: 0,
        failed: 1,
        items: [{ ...item("CAP-1"), status: "FAIL", priority: null, run_id: "" }],
      }),
    );
    render(<TestExplorerView />);

    const row = await screen.findByTestId("test-row-CAP-1");
    expect(screen.getByTestId("test-status-CAP-1")).toHaveTextContent("FAILED");
    expect(screen.getByTestId("test-status-CAP-1")).toHaveClass("badge-danger");
    expect(within(row).getAllByText("Not recorded")).toHaveLength(2); // priority and run
    expect(cardValues()).toEqual(["1", "0", "1", "0"]);

    const runLine = screen.getByTestId("test-explorer-run");
    expect(runLine).toHaveTextContent("RUN-CI-42-ABCDEF12 · commit abcdef1");
    expect(runLine).toHaveTextContent("1 Dec 2026");
    expect(within(runLine).getByRole("link")).toHaveAttribute("href", expect.stringMatching(/\/actions\/runs\/42$/));
    expect(screen.getByTestId("test-explorer-container")).not.toHaveTextContent(
      /zero|verified|strict|regressions? in release|\b11 layers|RUN-LATEST|MEDIUM/i,
    );
  });

  it("shows no count before the API answers, and unavailable after it fails", async () => {
    let fail: () => void = () => {};
    stubFetch(
      () =>
        new Promise<Response>((resolve) => {
          fail = () => resolve(jsonResponse({ detail: "Evidence service unavailable" }, 503));
        }),
    );
    render(<TestExplorerView />);
    expect(cardValues()).toEqual(["—", "—", "—", "—"]);
    expect(screen.getByTestId("test-explorer-run")).toHaveTextContent("Stored run: loading");

    fail();
    await screen.findByTestId("test-explorer-unavailable");
    expect(cardValues()).toEqual(["unavailable", "unavailable", "unavailable", "unavailable"]);
    expect(screen.getByTestId("test-explorer-run")).toHaveTextContent("Stored run: unavailable");
    expect(screen.getByTestId("test-explorer-container")).not.toHaveTextContent(/Showing|PASSED tests|\b0\b/);
  });

  it.each(["view-evidence-btn-CAP-1", "test-row-CAP-1"])(
    "opens the dialog from %s and gives the focus back to the Evidence button",
    async (trigger) => {
      stubFetch((url) =>
        new URL(url).pathname.endsWith("/qa/tests/CAP-1") ? jsonResponse(evidence) : jsonResponse(list("CAP-1")),
      );
      render(<TestExplorerView />);

      fireEvent.click(await screen.findByTestId(trigger));
      expect(screen.getByRole("dialog")).toBeInTheDocument();
      fireEvent.click(screen.getByTestId("close-evidence-modal"));
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
      expect(screen.getByTestId("view-evidence-btn-CAP-1")).toHaveFocus();
    },
  );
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

  it("picks state colours with classes: failed count, priority, failed check", async () => {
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
    expect(failing).toHaveClass("ed-check", "is-danger");
    expect(screen.getByTestId("assertion-item-0")).toHaveClass("ed-check", "is-success");
    const result = within(screen.getByTestId("test-evidence-modal")).getByText("Result").nextElementSibling;
    expect(result).toHaveTextContent("FAILED");
    expect(result).toHaveClass("ed-result", "is-danger");
  });
});
