import { fetchQARunDetails, fetchQaValueMetrics, request } from "../../api";
import type { ApiSchema } from "../../apiContract";
import { ciRunUrl } from "../../components/evidenceFormat";
import { useApiResource } from "../../hooks/useApiResource";
import type { QaPlatformState } from "../useQaPlatform";
import { compareRevisions, latestRunResult, storedRun } from "./qaPlatformFormat";

const REPO = "https://github.com/madhurprayag1-cpu/qa-intelligence-hub";
const ACTIONS = `${REPO}/actions`;
const NOT_MEASURED = "Not measured in available evidence";
const METRIC_IDS = new Set(["flaky_tests", "requirements_covered", "fuzz_cases", "mutation_score", "live_change_failure_rate", "escaped_defects"]);
type Props = Pick<QaPlatformState, "latestEvidence" | "latestEvidenceState" | "setQaSubTab">;

export function EngineeringOverview({ qa }: { qa: Props }) {
  const run = qa.latestEvidenceState === "ok" ? storedRun(qa.latestEvidence) : null;
  const result = latestRunResult(qa.latestEvidence, qa.latestEvidenceState);
  const runId = run?.run_id ?? null;
  const testedRevision = run?.commit_sha;
  const hasFullRevision = Boolean(testedRevision && /^[0-9a-f]{40}$/i.test(testedRevision));
  const evidenceKey = runId && hasFullRevision ? `${runId}:${testedRevision}` : null;
  const details = useApiResource(evidenceKey, (signal) => fetchQARunDetails(runId ?? "", { signal }));
  const ready = useApiResource("engineering-readiness", (signal) => request<ApiSchema<"ReadinessResponse">>("/health/ready", { signal, cache: "no-store" }));
  const value = useApiResource("engineering-metrics", (signal) => fetchQaValueMetrics({ signal }));
  const runUrl = ciRunUrl(runId);
  const detail = details.data;
  const matchesSnapshot = Boolean(run && hasFullRevision && detail?.evidence_available &&
    detail.run_id === runId && detail.commit_sha === testedRevision &&
    detail.total_tests === run.total_tests && detail.passed_tests === run.passed_tests &&
    detail.failed_tests === run.failed_tests && detail.skipped_tests === (run.skipped_tests ?? 0));
  const conflictingDetails = Boolean(detail?.evidence_available && !matchesSnapshot);
  const unverifiedRevision = Boolean(run && !hasFullRevision);
  const layers = matchesSnapshot && detail ? Object.entries(detail.layer_breakdown ?? {}) : [];
  const serving = ready.data?.revision;
  const database = ready.data?.checks?.database;
  const metrics = value.data?.sections.flatMap((section) => section.metrics).filter((metric) => METRIC_IDS.has(metric.id)) ?? [];
  return (
    <div className="card fade-in" data-testid="engineering-overview">
      <h2 className="card-title">Engineering &amp; Release Overview</h2>
      <p className="card-subtitle">Engineering walkthrough · read-only evidence, not a release authorization or enterprise SLA.</p>
      <section className="qpv-engineering-section" aria-labelledby="engineering-workflow">
        <h3 className="qpv-engineering-heading" id="engineering-workflow">1. Architecture &amp; delivery workflow</h3>
        <p className="qpv-engineering-copy">Five synthetic business domains use React, FastAPI and PostgreSQL. GitHub Actions executes tests and stores revision-bound evidence; Vercel hosts the public demo. No real client data is required.</p>
        <ol className="qpv-engineering-copy qpv-engineering-list">
          <li>Owner-authorized requirement and scoped plan</li>
          <li>Isolated development, independent review and regression testing</li>
          <li>Exact revision CI and security gates; controlled staging and rollback rehearsal</li>
          <li>Authorized promotion, production smoke checks and monitoring</li>
        </ol>
        <p className="qpv-engineering-copy">Workflow design, not a claim that every step has been executed for a particular requirement. <a className="qpv-engineering-link" href={`${REPO}/blob/main/docs/AUTONOMOUS_DELIVERY.md`}>Delivery roadmap</a>.</p>
      </section>
      <section className="qpv-engineering-section" aria-labelledby="engineering-ci">
        <h3 className="qpv-engineering-heading" id="engineering-ci">2. Stored CI evidence (not necessarily the newest GitHub run)</h3>
        <p data-testid="engineering-ci-status" className={conflictingDetails || unverifiedRevision ? "qpv-text-muted" : result.tone}>
          {conflictingDetails ? "Stored evidence mismatch — unverified" : unverifiedRevision ? "Stored revision unavailable — unverified" : `${result.label} — ${result.detail}`}
        </p>
        {run && <p className="qpv-engineering-copy">Run: {run.run_id} · Revision: <code className="qpv-engineering-sha">{run.commit_sha || "Unknown"}</code> · Measured: {run.timestamp || "Unknown"}{runUrl && <> · <a className="qpv-engineering-link" href={runUrl}>Source CI run</a></>}</p>}
        <div className="qa-grid">
          {layers.map(([layer, counts]) => <div className="stat-card" key={layer}><span className="stat-label">{layer}</span><span className="stat-value">{counts.passed}/{counts.total}</span><span className="stat-detail qpv-engineering-wrap">Passed; {counts.failed} failed</span></div>)}
        </div>
        {!layers.length && <p className="qpv-engineering-copy">{details.loading ? "Loading stored layer evidence…" : NOT_MEASURED}</p>}
        <p className="qpv-engineering-copy">Frontend, additional cross-browser and security workflow outcomes are not inferred from stored counts. <a className="qpv-engineering-link" href={ACTIONS}>Latest GitHub Actions runs</a> · <button type="button" className="subnav-btn" onClick={() => qa.setQaSubTab("runs")}>Run Explorer</button></p>
      </section>
      <section className="qpv-engineering-section" aria-labelledby="engineering-live">
        <h3 className="qpv-engineering-heading" id="engineering-live">3. Live readiness &amp; revision comparison</h3>
        <p data-testid="engineering-serving-revision">Serving backend revision: <code className="qpv-engineering-sha">{serving || (ready.loading ? "Checking…" : "Unavailable")}</code></p>
        <p data-testid="engineering-revision-comparison">{compareRevisions(run?.commit_sha, serving)}</p>
        <p data-testid="engineering-readiness">{ready.data ? `Readiness: ${ready.data.status}; database: ${database?.status || "unknown"}` : ready.loading ? "Checking readiness…" : "Readiness unavailable or not ready"}{database && Number.isFinite(database.latency_ms) && ` · DB probe: ${database.latency_ms} ms (single request, not service latency percentile)`}</p>
        <button type="button" className="subnav-btn" onClick={ready.reload} disabled={ready.loading}>Refresh readiness</button>
        <p className="qpv-engineering-copy">Incidents, production smoke and actual staging rollback: {NOT_MEASURED} here. Inspect <a className="qpv-engineering-link" href={ACTIONS}>native monitoring and release runs</a> and <a className="qpv-engineering-link" href={`${REPO}/issues`}>incident records</a>. A successful build is not evidence of promotion.</p>
      </section>
      <section className="qpv-engineering-section" aria-labelledby="engineering-value">
        <h3 className="qpv-engineering-heading" id="engineering-value">4. Measured engineering outcomes &amp; traceability</h3>
        {value.data && <p className="qpv-engineering-copy">Metrics snapshot: {value.data.generated_at} · window: {value.data.window_days} days. Historical evidence, not a current gate.</p>}
        <div className="qa-grid">{metrics.map((metric) => <div className="stat-card" key={metric.id}><span className="stat-label">{metric.label}</span><span className="stat-value">{metric.status === "ok" ? metric.display : "N/A"}</span><span className="stat-detail qpv-engineering-wrap">{metric.detail}</span><span className="stat-detail qpv-engineering-wrap">Source: {metric.source}</span></div>)}</div>
        {!metrics.length && <p className="qpv-engineering-copy">{value.loading ? "Loading historical metrics…" : NOT_MEASURED}</p>}
        <p className="qpv-engineering-copy"><a className="qpv-engineering-link" href={`${REPO}/blob/main/COVERAGE_MATRIX.md`}>Requirement-to-test traceability</a> · <button type="button" className="subnav-btn" onClick={() => qa.setQaSubTab("value")}>QA Value</button> · <button type="button" className="subnav-btn" onClick={() => qa.setQaSubTab("tests")}>Test Explorer</button></p>
      </section>
    </div>
  );
}
