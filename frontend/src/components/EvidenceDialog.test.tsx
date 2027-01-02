import { fireEvent, render, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { ApiSchema } from "../apiContract";
import { stubDialogMethods } from "../test/dialogMock";
import { jsonResponse, stubFetch } from "../test/fetchMock";
import { readSource } from "../test/styleHygiene";
import { EvidenceDialog } from "./EvidenceDialog";
import { ciRunUrl, describeResult, orNotRecorded, runStatus, shortSha, sourceRevisionUrl } from "./evidenceFormat";

/** A stored record as the API sends it: only the fields a CI snapshot holds are filled. */
const evidence = {
  actual_result: "Test failed",
  assertions: [],
  capability_id: "CAP-AIR-SEARCH",
  commit_sha: "abcdef1234567890",
  defect_association: null,
  domain: "AIRLINE",
  duration_ms: 1250,
  duration_recorded: true,
  duration_sec: 1.25,
  endpoint: null,
  environment: "github_actions_ci",
  evidence_artifact: "GitHub Actions CI run #42; JUnit XML testcase search",
  execution_id: "",
  expected_result: "Test completes with all assertions passing",
  failure_reason: "AssertionError: 3 != 4",
  feature: "Search flights",
  http_method: null,
  layer: "API",
  preconditions: null,
  priority: null,
  response_status: null,
  response_validation: null,
  run_id: "RUN-CI-42-ABCDEF12",
  sensitive_data_masked: false,
  source_file: "tests/api/test_flights.py",
  source_function: "test_search_flights",
  status: "FAIL",
  test_id: "pytest::tests.api.test_flights::test_search_flights",
  test_name: "Search flights",
  timestamp: "2026-12-01T00:00:01Z",
} satisfies ApiSchema<"QaTestEvidence">;

beforeEach(stubDialogMethods);

async function openDialog(answer: object = evidence, props: { runId?: string; onClose?: () => void } = {}) {
  const fetchMock = stubFetch(() => jsonResponse(answer));
  render(<EvidenceDialog testId="CAP-AIR-SEARCH" onClose={props.onClose ?? (() => {})} runId={props.runId} />);
  await screen.findByTestId("evidence-result");
  return { dialog: screen.getByRole("dialog"), fetchMock };
}

describe("EvidenceDialog", () => {
  it("shows a failed record as failed, with its run, commit and CI link", async () => {
    const { dialog } = await openDialog();

    expect(dialog).toHaveAccessibleName("Search flights");
    expect(screen.getByTestId("evidence-result")).toHaveTextContent("FAILED");
    expect(screen.getByTestId("evidence-result")).toHaveClass("ed-result", "is-danger");
    expect(dialog).not.toHaveTextContent(/pass(ed)?\b/i);
    expect(dialog).toHaveTextContent("Failure reason: AssertionError: 3 != 4");
    expect(dialog).toHaveTextContent("RUN-CI-42-ABCDEF12");
    expect(within(dialog).getByText("abcdef1")).toBeInTheDocument();
    expect(dialog).toHaveTextContent("1.25 s");
    expect(screen.getByTestId("evidence-ci-link")).toHaveAttribute(
      "href",
      "https://github.com/madhurprayag1-cpu/qa-intelligence-hub/actions/runs/42",
    );
  });

  it("keeps a runner PASS separate from incomplete semantic proof", async () => {
    await openDialog({ ...evidence, status: "PASS", failure_reason: null, semantic_proof_status: "unverified", evidence_level: "runner_report" });
    expect(screen.getByTestId("evidence-result")).toHaveClass("is-warning");
    expect(screen.getByTestId("evidence-provenance")).toHaveTextContent("Semantic proof status: unverified");
    expect(screen.getByTestId("evidence-provenance")).toHaveTextContent("Incomplete: no independent proof items recorded.");
    expect(screen.queryByTestId("evidence-source-link")).not.toBeInTheDocument();
  });

  it("shows recorded failure proof, expected versus actual, and individual retries", async () => {
    const sha = "abcdef1234567890abcdef1234567890abcdef12";
    await openDialog({
      ...evidence,
      status: "FLAKY", commit_sha: sha, semantic_proof_status: "unverified",
      recorded_source: { path: "tests/api/test_flights.py", line: 17 },
      proof_items: [{ kind: "failure", description: "Difference", path: "tests/api/test_flights.py", line: 17, expected: "12", actual: "13" }],
      attempts: [{ retry: 0, status: "FAIL", duration_ms: 100 }, { retry: 1, status: "PASS", duration_ms: 150 }],
    });
    expect(screen.getByTestId("evidence-result")).toHaveTextContent("FLAKY");
    expect(screen.getByTestId("evidence-source-link")).toHaveAttribute("href", `https://github.com/madhurprayag1-cpu/qa-intelligence-hub/blob/${sha}/tests/api/test_flights.py#L17`);
    expect(screen.getByTestId("evidence-proof-items")).toHaveTextContent("Expected: 12Actual: 13");
    expect(screen.getByTestId("evidence-attempts")).toHaveTextContent("Attempt 1");
    expect(screen.getByTestId("evidence-attempts")).toHaveTextContent("Attempt 2");
  });

  it("reads bounded history only when requested, retains missing records, and opens exact detail", async () => {
    const before = "abcdef1234567890abcdef1234567890abcdef12";
    const after = "fedcba1234567890fedcba1234567890fedcba12";
    const newerRun = "RUN-CI-42-ABCDEF12";
    const olderRun = "RUN-CI-41-ABCDEF12";
    const item = { timestamp: evidence.timestamp, attempts: null, failure_reason: null, run_url: null, compare_url: null };
    const response = {
      test_id: "stable-id", requested_runs: 20, retained_runs: 4, matched_runs: 3, scanned_runs: 4,
      unreadable_files: 0, history_complete: false, selection_complete: true,
      summary: { passed: 1, failed: 2, flaky: 1, retried: 0, evidence_gap: 0, not_recorded: 1, other: 0, fail_to_pass: 1 },
      items: [
        {
          ...item, run_id: newerRun, test_id: "newer-id", detail_available: true, commit_sha: after, status: "PASS", transition_from_run_id: olderRun,
          recorded_result: { expected: "total 150.00", actual: "total 150.00", assertion: null },
          trace: { run_url: "https://github.com/madhurprayag1-cpu/qa-intelligence-hub/actions/runs/42", artifact_name: "ci-evidence-backend", per_test_link: false },
          explanation: {
            likely_cause: "Likely cause: the test's own file changed between these revisions. Not proven.", same_revision: false, test_file_changed: true, commit_count: 3,
            commits: [{ sha: "e".repeat(40), subject: "fix: price rounding (#77)", pr: 77 }],
            failed_run: { run_id: olderRun, failure_reason: "Failure recorded; inspect original CI evidence.", result: null },
            passed_run: { run_id: newerRun, failure_reason: null, result: null },
          },
        },
        { ...item, run_id: olderRun, test_id: "older-id", detail_available: true, commit_sha: before, status: "FAIL", transition_from_run_id: null },
        { ...item, run_id: "RUN-CI-40-ABCDEF12", test_id: "compact-id", detail_available: false, run_attempt: 2, flaky: true, commit_sha: null, status: "FAIL", transition_from_run_id: null },
        { ...item, run_id: "RUN-CI-39-ABCDEF12", test_id: null, detail_available: false, commit_sha: null, status: "NOT_RECORDED", transition_from_run_id: null },
      ],
    };
    const mock = stubFetch((url) => String(url).includes("/qa/test-history") ? jsonResponse(response) : jsonResponse({ ...evidence, stable_test_id: "stable-id", run_id: String(url).includes(olderRun) ? olderRun : newerRun }));
    render(<EvidenceDialog testId="CAP-AIR-SEARCH" onClose={() => {}} />);
    await screen.findByTestId("evidence-result");
    expect(mock.mock.calls).toHaveLength(1);
    fireEvent.click(screen.getByRole("button", { name: "History" }));
    const list = await screen.findByTestId("evidence-history-list");
    expect(screen.getByTestId("evidence-history-coverage")).toHaveTextContent("not a complete execution history");
    expect(screen.getByTestId("evidence-history-summary")).toHaveTextContent("1 passed, 2 failed, 1 flaky, 0 with retries, 1 fail-to-pass change(s), 1 not recorded");
    expect(screen.getByTestId("evidence-history-explanation")).toHaveTextContent("Likely cause: the test's own file changed");
    expect(screen.getByTestId("evidence-history-explanation")).toHaveTextContent("Test file changed: yes");
    expect(screen.getByTestId("evidence-history-explanation")).toHaveTextContent("3 commit(s) between the two runs (first 1 shown)");
    expect(within(screen.getByTestId("evidence-history-explanation")).getByRole("link", { name: "PR 77" })).toHaveAttribute("href", "https://github.com/madhurprayag1-cpu/qa-intelligence-hub/pull/77");
    expect(screen.getByTestId("evidence-history-trace")).toHaveTextContent("ci-evidence-backend");
    expect(within(list).getAllByTestId("evidence-history-result")).toHaveLength(1);
    expect(within(list).getAllByText(/Expected \/ actual: Not recorded/i).length).toBeGreaterThan(0);
    expect(within(list).getAllByRole("button", { name: "View proof" })).toHaveLength(2);
    expect(within(list).getByText("Summary only; full proof not retained.")).toBeInTheDocument();
    expect(within(list).getByText("FLAKY")).toBeInTheDocument();
    expect(within(list).getByText("PASSED")).toHaveClass("badge-warning");
    expect(within(list).getAllByRole("link", { name: "CI run" })[2]).toHaveAttribute("href", "https://github.com/madhurprayag1-cpu/qa-intelligence-hub/actions/runs/40/attempts/2");
    expect(within(list).getByRole("link", { name: "Compare revisions" })).toHaveAttribute("href", `https://github.com/madhurprayag1-cpu/qa-intelligence-hub/compare/${before}...${after}`);
    expect(mock.mock.calls[1]?.[0]).toMatch(/test_id=stable-id&limit=20$/);
    fireEvent.change(screen.getByTestId("evidence-history-limit"), { target: { value: "10" } });
    const updated = await screen.findByTestId("evidence-history-list");
    expect(mock.mock.calls[2]?.[0]).toMatch(/test_id=stable-id&limit=10$/);
    fireEvent.click(within(updated).getAllByRole("button", { name: "View proof" })[1]!);
    expect(await screen.findByTestId("evidence-result")).toHaveTextContent("FAILED");
    expect(mock.mock.calls[3]?.[0]).toMatch(/qa\/tests\/older-id\?run_id=RUN-CI-41-ABCDEF12$/);
  });

  it("opens on the History tab when asked to", async () => {
    const history = {
      test_id: "x", requested_runs: 20, retained_runs: 0, matched_runs: 0, scanned_runs: 0, unreadable_files: 0,
      history_complete: false, selection_complete: true,
      summary: { passed: 0, failed: 0, flaky: 0, retried: 0, evidence_gap: 0, not_recorded: 0, other: 0, fail_to_pass: 0 },
      items: [],
    };
    stubFetch((url) => String(url).includes("/qa/test-history") ? jsonResponse(history) : jsonResponse(evidence));
    render(<EvidenceDialog testId="CAP-AIR-SEARCH" initialTab="history" onClose={() => {}} />);
    expect(await screen.findByTestId("evidence-history-coverage")).toBeInTheDocument();
    expect(screen.queryByTestId("evidence-result")).not.toBeInTheDocument();
  });

  it("adds nothing for the values that were not stored", async () => {
    const { dialog } = await openDialog({
      ...evidence,
      status: "PASS",
      failure_reason: null,
      commit_sha: null,
      environment: null,
      timestamp: null,
      source_function: "",
      evidence_artifact: "",
      run_id: "RUN-LOCAL",
    });

    expect(screen.getByTestId("evidence-no-checks")).toHaveTextContent("This run stored no per-check details.");
    expect(screen.queryByTestId("test-assertion-list")).not.toBeInTheDocument();
    expect(screen.queryByTestId("evidence-http")).not.toBeInTheDocument();
    expect(screen.queryByTestId("evidence-ci-link")).not.toBeInTheDocument();
    expect(dialog).not.toHaveTextContent(/HTTP|mask|redacted|EXEC-|verified/i);
    for (const label of ["Commit", "Environment", "Recorded at"]) {
      expect(within(dialog).getByText(label).nextElementSibling).toHaveTextContent("Not recorded");
    }
    expect(dialog).toHaveTextContent("Function: Not recorded");
    expect(dialog).toHaveTextContent("Evidence reference: Not recorded");
  });

  it("shows stored checks and a stored HTTP request when a record holds them", async () => {
    const check = (name: string, status: string) => ({ assertion_index: 0, name, status, expected: "200", actual: "500" });
    const { dialog } = await openDialog({
      ...evidence,
      http_method: "GET",
      endpoint: "/flights",
      assertions: [check("status ok", "PASS"), check("body ok", "FAIL")],
    });

    expect(screen.getByTestId("assertion-item-0")).toHaveClass("ed-check", "is-success");
    expect(screen.getByTestId("assertion-item-1")).toHaveClass("ed-check", "is-danger");
    expect(screen.getByTestId("assertion-item-1")).toHaveTextContent("body okFAILEDExpected: 200Actual: 500");
    expect(screen.getByTestId("evidence-http")).toHaveTextContent("Request: GET /flights");
    // No response status was stored, so none is shown.
    expect(dialog).not.toHaveTextContent("HTTP null");
    expect(screen.getByTestId("evidence-http")).not.toHaveTextContent("Response");
  });

  it("asks for the result of the given run", async () => {
    const { fetchMock } = await openDialog(evidence, { runId: "RUN-CI-42-ABCDEF12" });
    expect(fetchMock.mock.calls[0]?.[0]).toMatch(/\/qa\/tests\/CAP-AIR-SEARCH\?run_id=RUN-CI-42-ABCDEF12$/);
  });

  it("says that the evidence is unavailable when the API fails, and retries", async () => {
    let calls = 0;
    stubFetch(() => {
      calls += 1;
      return calls === 1 ? jsonResponse({ detail: "No stored record" }, 404) : jsonResponse(evidence);
    });
    render(<EvidenceDialog testId="CAP-AIR-SEARCH" onClose={() => {}} />);

    expect(screen.getByRole("dialog")).toHaveAccessibleName("Stored test result");
    expect(await screen.findByTestId("evidence-load-error")).toHaveTextContent("Test evidence unavailable");
    expect(screen.queryByTestId("evidence-result")).not.toBeInTheDocument();

    fireEvent.click(screen.getByTestId("evidence-load-error-retry"));
    expect(await screen.findByTestId("evidence-result")).toBeInTheDocument();
  });

  it("says that a test has no stored result only for a 404", async () => {
    stubFetch(() => jsonResponse({ detail: "Evidence for test 'CAP-AIR-SEARCH' not found" }, 404));
    render(<EvidenceDialog testId="CAP-AIR-SEARCH" runId="RUN-CI-42-ABCDEF12" onClose={() => {}} />);

    const error = await screen.findByTestId("evidence-load-error");
    expect(error).toHaveTextContent("No stored result for CAP-AIR-SEARCH in this run (RUN-CI-42-ABCDEF12).");
    expect(error).not.toHaveTextContent("Could not load");
  });

  it.each([
    ["a server error with a reason", () => jsonResponse({ detail: "Evidence snapshot could not be loaded" }, 500), "Evidence snapshot could not be loaded"],
    ["a gateway page", () => new Response("<html>504</html>", { status: 504 }), "HTTP 504"],
    ["no connection", () => Promise.reject(new TypeError("Failed to fetch")), "Could not reach the server"],
  ])("%s reads as not loaded, never as no result", async (_name, answer, reason) => {
    for (const runId of ["RUN-CI-42-ABCDEF12", undefined]) {
      stubFetch(answer);
      const { unmount } = render(<EvidenceDialog testId="CAP-AIR-SEARCH" runId={runId} onClose={() => {}} />);

      const error = await screen.findByTestId("evidence-load-error");
      expect(error).toHaveTextContent("Could not load the stored result.");
      expect(error).toHaveTextContent(reason);
      expect(error).not.toHaveTextContent(/no stored result|not found|<html/i);
      unmount();
    }
  });

  it("keeps the focus in the dialog when Retry goes away: it moves to the heading", async () => {
    let up = false;
    stubFetch(() => (up ? jsonResponse(evidence) : jsonResponse({ detail: "down" }, 503)));
    render(<EvidenceDialog testId="CAP-AIR-SEARCH" onClose={() => {}} />);
    const retry = await screen.findByTestId("evidence-load-error-retry");
    retry.focus();
    up = true;
    fireEvent.click(retry);

    await screen.findByTestId("evidence-result");
    expect(screen.getByRole("heading", { name: "Search flights" })).toHaveFocus();
  });

  it.each([
    [{ duration_ms: 0, duration_sec: 0, duration_recorded: false }, "Not recorded"],
    [{ duration_ms: 0, duration_sec: 0, duration_recorded: true }, "0 ms"],
  ])("duration %o reads as %s", async (duration, text) => {
    const { dialog } = await openDialog({ ...evidence, ...duration });
    expect(within(dialog).getByText("Duration").nextElementSibling).toHaveTextContent(new RegExp(`^${text}$`));
  });

  it("closes from the Close button and from a click outside, not from a click inside", async () => {
    const onClose = vi.fn();
    const { dialog } = await openDialog(evidence, { onClose });
    expect(screen.getByTestId("close-evidence-modal")).toHaveFocus();

    fireEvent.click(screen.getByTestId("evidence-result"));
    expect(onClose).not.toHaveBeenCalled();
    fireEvent.click(dialog);
    expect(onClose).toHaveBeenCalledTimes(1);
    fireEvent.click(screen.getByTestId("close-evidence-modal"));
    expect(onClose).toHaveBeenCalledTimes(2);
  });

  it("keeps its styles in EvidenceDialog.css, with theme colours only", () => {
    const css = readSource(import.meta.url, "./EvidenceDialog.css");
    for (const text of [readSource(import.meta.url, "./EvidenceDialog.tsx"), css]) {
      expect(text).not.toMatch(/style=\{|#[0-9a-fA-F]{3,8}\b|rgba?\(|hsla?\(/);
    }
  });
});

describe("evidence formatting", () => {
  it("names each result and never shows an unknown one as passed", () => {
    expect(describeResult("PASS")).toEqual({ label: "PASSED", tone: "success" });
    expect(describeResult("failed")).toEqual({ label: "FAILED", tone: "danger" });
    expect(describeResult("SKIP")).toEqual({ label: "SKIPPED", tone: "warning" });
    expect(describeResult("BLOCKED")).toEqual({ label: "BLOCKED", tone: "warning" });
    expect(describeResult(null)).toEqual({ label: "UNKNOWN", tone: "warning" });
  });

  it("reads a run with a failed test as failed, whatever its status says", () => {
    expect(runStatus({ overall_status: "PASS", failed: 1 })).toBe("FAIL");
    expect(runStatus({ overall_status: "FAIL", failed: 0 })).toBe("FAIL");
    expect(runStatus({ overall_status: "PASS", failed: 0 })).toBe("PASS");
  });

  it("links only to runs stored by CI", () => {
    expect(ciRunUrl("RUN-CI-50598718787-CEE18089")).toMatch(/\/actions\/runs\/50598718787$/);
    for (const other of ["RUN-1", "RUN-CI-", "RUN-CI-12", "X-RUN-CI-12-AB", "RUN-CI-1/2-AB", "", null]) {
      expect(ciRunUrl(other)).toBeNull();
    }
  });

  it("never guesses a source path or revision", () => {
    const sha = "abcdef1234567890abcdef1234567890abcdef12";
    expect(sourceRevisionUrl("tests/a.py", sha, 4)).toContain("/tests/a.py#L4");
    expect(sourceRevisionUrl("a.py", sha)).toBeNull();
    expect(sourceRevisionUrl("tests/../a.py", sha)).toBeNull();
    expect(sourceRevisionUrl("https://invalid.example/tests/a.py", sha)).toBeNull();
    expect(sourceRevisionUrl("tests/a.py", "abcdef1")).toBeNull();
  });

  it("says Not recorded for empty values", () => {
    expect(orNotRecorded("")).toBe("Not recorded");
    expect(orNotRecorded(null)).toBe("Not recorded");
    expect(shortSha(null)).toBe("Not recorded");
    expect(shortSha("abcdef1234567")).toBe("abcdef1");
  });
});
