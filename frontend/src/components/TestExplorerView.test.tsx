import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { jsonResponse, requestUrl, stubFetch } from "../test/fetchMock";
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
    duration_formatted: "5ms",
    run_id: "RUN-1",
    execution_timestamp: "2026-12-01T00:00:00Z",
    evidence_available: true,
  };
}

function list(...ids: string[]) {
  return { total: ids.length, passed: ids.length, failed: 0, skipped: 0, blocked: 0, items: ids.map(item) };
}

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
