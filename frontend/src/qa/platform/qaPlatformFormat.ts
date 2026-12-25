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
  tone: "qpv-text-success" | "qpv-text-danger" | "qpv-text-muted";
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

/**
 * Result of the latest stored CI run. PASSED needs an answer from the API with
 * no failed test and every test counted as passed or skipped; anything the API
 * does not state is "unavailable".
 */
export function latestRunResult(evidence: EvidenceLatestResponse | null, state: LoadState): ResultView {
  const unavailable: ResultView = { label: "unavailable", tone: "qpv-text-muted", detail: "No stored CI run could be read" };
  if (state === "loading") return { label: "\u2026", tone: "qpv-text-muted", detail: "Loading the latest stored CI run" };
  const run = state === "ok" ? storedRun(evidence) : null;
  if (!run || run.failed_tests == null || run.passed_tests == null || run.total_tests == null) return unavailable;
  const counts = `${run.passed_tests} of ${run.total_tests} tests passed`;
  if (run.failed_tests > 0) {
    return { label: "FAILED", tone: "qpv-text-danger", detail: `${counts}, ${run.failed_tests} failed` };
  }
  if (run.passed_tests + (run.skipped_tests ?? 0) !== run.total_tests) return { ...unavailable, detail: counts };
  return { label: "PASSED", tone: "qpv-text-success", detail: counts };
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
