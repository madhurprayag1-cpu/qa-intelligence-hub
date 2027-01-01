import type { CatalogSummary, EvidenceLatestResponse } from "../../api";
import type { LoadState } from "../../displayCount";
import { formatDateTime } from "../../format";
import type { QualityGateResponse, SelfHealRecommendation } from "../../types";

/** A run signal as text. Signals are free-form, so plain values show as-is and a missing one as N/A. */
export function signalText(value: unknown): string {
  if (typeof value === "number" || typeof value === "string" || typeof value === "boolean") return String(value);
  return value == null ? "N/A" : JSON.stringify(value);
}

/**
 * A RAG citation's source. It is the document's own `source` metadata (any JSON
 * a client sent when indexing it), else its document_id: text and numbers show
 * as-is, an empty value shows nothing and anything else as JSON.
 */
export function citationSource(value: unknown): string | number | null {
  if (typeof value === "string" || typeof value === "number") return value;
  if (value == null || typeof value === "boolean") return null;
  return JSON.stringify(value);
}

/** What a QA card shows for a result: the words, their colour class and a line of detail. */
export interface ResultView {
  label: string;
  tone: "qpv-text-success" | "qpv-text-danger" | "qpv-text-muted" | "qpv-text-secondary";
  detail: string;
}

/** The stored run, or null when the API has none (its placeholder has the run ID "NONE"). */
export function storedRun(evidence: EvidenceLatestResponse | null): EvidenceLatestResponse | null {
  if (!evidence?.run_id || evidence.run_id === "NONE" || !evidence.total_tests) return null;
  return evidence;
}

/** Run ID, short commit SHA and date of a stored run; a part the API does not give is left out. */
export function runStamp(run: EvidenceLatestResponse): string {
  return [run.run_id, run.commit_sha?.slice(0, 7), run.timestamp ? formatDateTime(run.timestamp) : null]
    .filter(Boolean)
    .join(" · ");
}

/** Test counts of one run, as the API gives them. */
export interface RunCounts {
  total_tests?: number | null;
  passed_tests?: number | null;
  failed_tests?: number | null;
  skipped_tests?: number | null;
}

/**
 * The one rule for the result of a run. Only a run in which every test passed
 * is a green PASSED: skipped tests, or no passed test at all, get neutral
 * words. Null when a count is missing or the counts do not add up.
 */
export function countsResult(run: RunCounts): ResultView | null {
  const { total_tests: total, passed_tests: passed, failed_tests: failed } = run;
  if (total == null || passed == null || failed == null) return null;
  const skipped = run.skipped_tests ?? 0;
  const counts = `${passed} of ${total} tests passed`;
  if (failed > 0) return { label: "FAILED", tone: "qpv-text-danger", detail: `${counts}, ${failed} failed` };
  if (total <= 0 || passed < 0 || skipped < 0 || passed + failed + skipped !== total) return null;
  if (passed === 0) return { label: "No tests passed", tone: "qpv-text-secondary", detail: `${skipped} of ${total} tests skipped` };
  if (skipped > 0) {
    return { label: `${passed} of ${total} passed, ${skipped} skipped`, tone: "qpv-text-secondary", detail: "No failed test, but not every test ran" };
  }
  return { label: "PASSED", tone: "qpv-text-success", detail: counts };
}

/** Result of the latest stored CI run; anything the API does not state is "unavailable". */
export function latestRunResult(evidence: EvidenceLatestResponse | null, state: LoadState): ResultView {
  const unavailable: ResultView = { label: "unavailable", tone: "qpv-text-muted", detail: "No stored CI run could be read" };
  if (state === "loading") return { label: "\u2026", tone: "qpv-text-muted", detail: "Loading the latest stored CI run" };
  const run = state === "ok" ? storedRun(evidence) : null;
  if (!run) return unavailable;
  return countsResult(run) ?? { ...unavailable, detail: "The stored test counts are missing or do not add up" };
}

/**
 * Limits of the preset gate policies that the simulation has an input for. The
 * backend decides (PRESET_POLICIES in qa-engine/quality_gate.py); a test
 * compares these values with that file.
 */
export const GATE_POLICIES = [
  { name: "PRODUCTION_STRICT", minPassRate: 1, maxCriticalDefects: 0, maxContractFailures: 0, minRagGroundedness: 0.85 },
  { name: "STAGING_STANDARD", minPassRate: 0.95, maxCriticalDefects: 0, maxContractFailures: 1, minRagGroundedness: 0.75 },
  { name: "DEV_PR_FAST", minPassRate: 0.9, maxCriticalDefects: 0, maxContractFailures: 2, minRagGroundedness: 0.7 },
];

/** A gate policy with its limits in words. */
export function gatePolicyLabel(policy: (typeof GATE_POLICIES)[number]): string {
  const atMost = (count: number, what: string) => `${count > 0 ? "up to " : ""}${count} ${what}${count === 1 ? "" : "s"}`;
  const passRate = `${policy.minPassRate < 1 ? "at least " : ""}${Math.round(policy.minPassRate * 100)}% pass`;
  const defects = atMost(policy.maxCriticalDefects, "critical defect");
  const contract = atMost(policy.maxContractFailures, "contract failure");
  return `${policy.name} (${passRate}, ${defects}, ${contract}, RAG at least ${policy.minRagGroundedness.toFixed(2)})`;
}

/** Number of layers in the catalog summary, or null when the summary does not list them. */
export function layerCount(summary: CatalogSummary | null): number | null {
  return Object.keys(summary?.by_layer ?? {}).length || null;
}

/**
 * Pass rate of a gate simulation. A stored rate that does not match the row's
 * own test counts is not a real rate, so it shows as N/A.
 */
export function gatePassRate(run: QualityGateResponse): string {
  if (!(run.total > 0) || !Number.isFinite(run.pass_rate)) return "N/A";
  if (Math.abs(run.pass_rate - run.passed_tests / run.total) > 0.005) return "N/A";
  return `${(run.pass_rate * 100).toFixed(1)}%`;
}

/** Who wrote a RAG answer: the offline mock or a named live provider. */
export function answerSource(provider: string | null | undefined): string {
  if (!provider) return "Answer (provider unavailable)";
  return /mock/i.test(provider) ? "Offline mock answer" : `Answer from ${provider}`;
}

/** The suggested locator, or null when the rules suggest none and a person has to look. */
export function suggestedLocator(result: SelfHealRecommendation): string | null {
  return (result.status === "VERIFIED" && result.healed_selector) || null;
}

/** A 0 to 1 score as a percentage; "n/a" when the API gives none. */
export function scoreText(score: number | null | undefined): string {
  return typeof score === "number" && Number.isFinite(score) ? `${(score * 100).toFixed(0)}%` : "n/a";
}

/** Only a full revision identity can establish equality; it is not release authorization. */
export function compareRevisions(tested?: string | null, serving?: string | null): string {
  if (!tested || !serving || !/^[0-9a-f]{40}$/i.test(tested) || !/^[0-9a-f]{40}$/i.test(serving)) return "Revision match not verified";
  return tested.toLowerCase() === serving.toLowerCase()
    ? "Same revision — release safety still requires separate gates"
    : "Different revisions — CI is not proof of what is live";
}
