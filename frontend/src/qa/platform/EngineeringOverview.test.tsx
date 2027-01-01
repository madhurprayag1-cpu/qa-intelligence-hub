import { render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { EvidenceLatestResponse } from "../../api";
import { fetchQARunDetails, fetchQaValueMetrics, request } from "../../api";
import { EngineeringOverview } from "./EngineeringOverview";
import { compareRevisions } from "./qaPlatformFormat";

vi.mock("../../api", () => ({
  fetchQARunDetails: vi.fn(),
  fetchQaValueMetrics: vi.fn(),
  request: vi.fn(),
}));

const tested = "a".repeat(40);
const live = "b".repeat(40);
const run: EvidenceLatestResponse = { run_id: "RUN-CI-123-AAAAAAAA", commit_sha: tested, total_tests: 3, passed_tests: 3, failed_tests: 0, skipped_tests: 0, pass_rate: 1, records: [], timestamp: "2027-01-01T00:00:00Z" };
const qa = { latestEvidence: run, latestEvidenceState: "ok" as const, setQaSubTab: vi.fn() };
const detail = (sha: string, total: number): Awaited<ReturnType<typeof fetchQARunDetails>> => {
  const layer = { API: { passed: total, total, failed: 0 } };
  return {
    blocked: 0, branch: "main", commit_sha: sha, domain_breakdown: {}, domains: {}, domains_executed: [],
    duration_formatted: "1s", duration_sec: 1, duration_seconds: 1, end_time: "", environment: "test",
    evidence_available: true, evidence_status: "AVAILABLE", execution_id: "", failed: 0, failed_tests: 0,
    layer_breakdown: layer, layers: layer, layers_executed: ["API"], overall_status: "PASSED",
    pass_rate: 1, passed: total, passed_tests: total, quality_gate: { audit_mode: "", passed: true, policy: "test", status: "PASSED" },
    quality_gate_result: "PASSED", run_id: "RUN-CI-123-AAAAAAAA", skipped: 0, skipped_tests: 0,
    start_time: "", status: "PASSED", timestamp: "2027-01-01T00:00:00Z", total_capabilities: 3,
    total_tests: total, transaction_id: "",
  };
};


beforeEach(() => {
  vi.resetAllMocks();
  vi.mocked(fetchQaValueMetrics).mockResolvedValue({ schema_version: 1, generated_at: "2027-01-01T00:00:00Z", repository: "madhurprayag1-cpu/qa-intelligence-hub", window_days: 30, source: { ci_run_id: null, ci_run_url: null, revision: tested }, sections: [] });
});

describe("Engineering evidence", () => {
  it("distinguishes exact revision equality, drift, and missing evidence", () => {
    expect(compareRevisions(tested, tested)).toContain("Same revision");
    expect(compareRevisions(tested, live)).toContain("Different revisions");
    expect(compareRevisions(tested.slice(0, 7), tested)).toBe("Revision match not verified");
    expect(compareRevisions(undefined, live)).toBe("Revision match not verified");
  });

  it("renders actual stored result and separates it from live readiness", async () => {
    vi.mocked(fetchQARunDetails).mockResolvedValue(detail(tested, 3));
    vi.mocked(request).mockResolvedValue({ revision: live, status: "ready", checks: { database: { status: "up", latency_ms: 7 } } });
    render(<EngineeringOverview qa={qa} />);
    expect(screen.getByTestId("engineering-ci-status")).toHaveTextContent("PASSED");
    await waitFor(() => expect(screen.getByTestId("engineering-revision-comparison")).toHaveTextContent("Different revisions"));
    expect(screen.getByTestId("engineering-serving-revision")).toHaveTextContent(live);
    expect(screen.getByTestId("engineering-readiness")).toHaveTextContent("DB probe: 7 ms");
    expect(await screen.findByText("3/3")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Source CI run" })).toHaveAttribute("href", "https://github.com/madhurprayag1-cpu/qa-intelligence-hub/actions/runs/123");
  });

  it("does not pass conflicting counts even for the same run and revision", async () => {
    vi.mocked(fetchQARunDetails).mockResolvedValue(detail(tested, 9));
    vi.mocked(request).mockResolvedValue({ revision: tested, status: "ready", checks: {} });
    render(<EngineeringOverview qa={qa} />);
    await waitFor(() => expect(screen.getByTestId("engineering-ci-status")).toHaveTextContent("Stored evidence mismatch — unverified"));
    expect(screen.queryByText("9/9")).not.toBeInTheDocument();
  });

  it("never treats mismatched run details or unavailable readiness as verified", async () => {
    vi.mocked(fetchQARunDetails).mockResolvedValue(detail(live, 9));
    vi.mocked(request).mockRejectedValue(new Error("health unavailable"));
    render(<EngineeringOverview qa={qa} />);
    await waitFor(() => expect(screen.getByTestId("engineering-readiness")).toHaveTextContent("unavailable or not ready"));
    expect(screen.getByTestId("engineering-revision-comparison")).toHaveTextContent("not verified");
    expect(screen.queryByText("9/9")).not.toBeInTheDocument();
    expect(screen.getByTestId("engineering-ci-status")).toHaveTextContent("unverified");
  });
});
