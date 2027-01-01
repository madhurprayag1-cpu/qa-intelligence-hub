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

/** Link only a literal recorded repository path and a full commit SHA. */
export function sourceRevisionUrl(file: string | null | undefined, sha: string | null | undefined, line?: number | null): string | null {
  if (!sha || !/^[a-f0-9]{40}$/i.test(sha)) return null;
  const match = /^((?:tests|backend\/tests|frontend\/src|qa-engine|ai-engine)\/[A-Za-z0-9_.-]+(?:\/[A-Za-z0-9_.-]+)*\.(?:py|tsx?|jsx?))$/.exec(file ?? "");
  const path = match?.[1];
  if (!path || path.split("/").some(part => part === "." || part === "..")) return null;
  const anchor = Number.isSafeInteger(line) && Number(line) > 0 ? `#L${line}` : "";
  return `${REPO_URL}/blob/${sha}/${path}${anchor}`;
}

/** Compare two exact revisions; no guessed branch or abbreviated SHA. */
export function compareRevisionUrl(before: string | null | undefined, after: string | null | undefined): string | null {
  return before && after && /^[a-f0-9]{40}$/i.test(before) && /^[a-f0-9]{40}$/i.test(after) && before !== after
    ? `${REPO_URL}/compare/${before}...${after}` : null;
}

/** Preserve exact run-attempt link only when it belongs to the stored run. */
export function exactCiRunUrl(runId: string, attempt: number | null | undefined): string | null {
  const base = ciRunUrl(runId);
  if (!base) return null;
  return Number.isSafeInteger(attempt) && Number(attempt) > 0 ? `${base}/attempts/${attempt}` : base;
}
