import type { QARunSummary } from "../api";
import { REPO_URL } from "./startHere";

/** Shown when the stored record has no value for a field. */
export const NOT_RECORDED = "Not recorded";

/** The API sends null, or "" for a text field that cannot be null, when nothing was stored. */
export function orNotRecorded(value: string | null | undefined): string {
  return value || NOT_RECORDED;
}

/** First seven characters of a commit SHA, as GitHub shows it. */
export function shortSha(sha: string | null | undefined): string {
  return sha ? sha.slice(0, 7) : NOT_RECORDED;
}

export type ResultTone = "success" | "danger" | "warning";

/** Label and tone of a stored result. Only PASS is green; an unknown status keeps its own name. */
export function describeResult(status: string | null | undefined): { label: string; tone: ResultTone } {
  const value = (status || "UNKNOWN").toUpperCase();
  if (value === "PASS" || value === "PASSED") return { label: "PASSED", tone: "success" };
  if (value === "FAIL" || value === "FAILED") return { label: "FAILED", tone: "danger" };
  if (value === "SKIP" || value === "SKIPPED") return { label: "SKIPPED", tone: "warning" };
  return { label: value, tone: "warning" };
}

/** Status of a whole run. A run with a failed test is never shown as passed. */
export function runStatus(run: Pick<QARunSummary, "overall_status" | "failed">): string {
  return run.failed > 0 ? "FAIL" : run.overall_status;
}

/** GitHub Actions page of a run stored by CI; null for any other run id. */
export function ciRunUrl(runId: string | null | undefined): string | null {
  const match = /^RUN-CI-(\d+)-/.exec(runId ?? "");
  return match ? `${REPO_URL}/actions/runs/${match[1]}` : null;
}
