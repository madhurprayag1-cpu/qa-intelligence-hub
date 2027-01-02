import type { OrchestratorPhase } from "../../api";
import { writeActionProps } from "../../components/ReadOnlyDemoContext";
import { displayCount } from "../../displayCount";
import type { QaPlatformState } from "../useQaPlatform";
import { CatalogFilters } from "./CatalogFilters";
import { CatalogPagination } from "./CatalogPagination";
import { CatalogTable } from "./CatalogTable";
import { countsResult, latestRunResult, layerCount, runStamp, storedRun } from "./qaPlatformFormat";

/** Chip look of a pipeline phase. A check that was not evaluated is neither passed nor failed; any unknown word stays red. */
function phaseChipTone(status: string): string {
  if (status === "PASSED") return "qpv-chip-phase--passed";
  return status === "NOT_EVALUATED" ? "badge-secondary" : "qpv-chip-phase--failed";
}

/** Test catalog sub-tab: scripted pipeline status, evidence snapshot, filters, table and paging. */
export function QaCatalogTab({ qa, readOnlyDemo }: { qa: QaPlatformState; readOnlyDemo: boolean }) {
  const {
    loadCatalogData,
    catalogLoading,
    handleTriggerOrchestrator,
    orchestratorRunning,
    orchestratorReport,
    catalogSummary,
    catalogSummaryState,
    latestEvidence,
    latestEvidenceState,
  } = qa;
  const layers = layerCount(catalogSummary);
  const run = latestEvidenceState === "ok" ? storedRun(latestEvidence) : null;
  const runTone = latestRunResult(latestEvidence, latestEvidenceState).tone;
  // The status text comes from the pipeline; it is green only when its own test counts are a full pass.
  const pipelineTone =
    orchestratorReport?.overall_status !== "PRODUCTION_READY"
      ? "qpv-text-danger"
      : countsResult({ ...orchestratorReport, total_tests: orchestratorReport.executed_tests })?.tone === "qpv-text-success"
        ? "qpv-text-success"
        : "qpv-text-secondary";
  return (
    <div className="fade-in qpv-stack-24">
      {/* 1. Scripted pipeline and catalog header */}
      <div className="card">
        <div className="card-header qpv-catalog-header">
          <div>
            <h2 className="card-title">Test Catalog and Stored CI Evidence</h2>
            <p className="card-subtitle" data-testid="catalog-summary-text">
              {displayCount(catalogSummary?.total_capabilities, catalogSummaryState)} catalog entries in{" "}
              {displayCount(layers, catalogSummaryState)} layers. The catalog lists the tests in the code; the stored CI
              run below is a separate snapshot, so the two totals can differ.
            </p>
          </div>

          <div className="qpv-row-center-10">
            <button
              type="button"
              className="btn btn-secondary"
              onClick={() => void loadCatalogData(1)}
              disabled={catalogLoading}
              aria-label="Refresh Catalog"
              aria-busy={catalogLoading}
            >
              <span className="qpv-catalog-refresh-icon" aria-hidden="true">
                {catalogLoading ? <span className="spinner" role="img" aria-label="Loading" /> : "🔄"}
              </span>
              Refresh Catalog
            </button>
            <button
              type="button"
              className="btn btn-primary qpv-bold"
              onClick={() => void handleTriggerOrchestrator()}
              {...writeActionProps(readOnlyDemo, orchestratorRunning)}
              data-testid="trigger-orchestrator-btn"
            >
              {orchestratorRunning ? (
                <span className="qpv-inline-row-6">
                  <span className="spinner" role="img" aria-label="Loading" /> Running scripted pipeline...
                </span>
              ) : (
                "🚀 Run Scripted Pipeline"
              )}
            </button>
          </div>
        </div>

        {/* Scripted pipeline result (if triggered) */}
        {orchestratorReport && (
          <div
            className={`fade-in qpv-orchestrator-banner ${pipelineTone === "qpv-text-success" ? "qpv-orchestrator-banner--ready" : "qpv-orchestrator-banner--blocked"}`}
          >
            <div className="qpv-row-between-mb8">
              <span className="qpv-verdict-title">
                Scripted pipeline result:{" "}
                <span className={pipelineTone}>
                  {orchestratorReport.overall_status}
                </span>{" "}
                ({orchestratorReport.run_id})
              </span>
              <span className="qpv-text-sm-secondary">
                Duration: {orchestratorReport.total_duration_sec}s | Executed: {orchestratorReport.executed_tests} tests
              </span>
            </div>
            <div className="qpv-phase-chips">
              {orchestratorReport.phases?.map((p: OrchestratorPhase, idx: number) => (
                <span
                  key={idx}
                  className={`qpv-chip-phase ${phaseChipTone(p.status)}`}
                >
                  {p.phase_name}: {p.status === "NOT_EVALUATED" ? "not evaluated" : p.status} ({Math.round(p.duration_ms)}ms)
                </span>
              ))}
            </div>
          </div>
        )}

        {/* Metrics Breakdown Grid */}
        <div className="qpv-domain-metrics">
          {[
            { label: "All Entries", value: displayCount(catalogSummary?.total_capabilities, catalogSummaryState), tone: "qpv-text-primary-hover" },
            { label: "Airline", value: displayCount(catalogSummary?.by_domain?.airline, catalogSummaryState), tone: "qpv-text-accent" },
            { label: "Healthcare", value: displayCount(catalogSummary?.by_domain?.healthcare, catalogSummaryState), tone: "qpv-text-info" },
            { label: "FinTech", value: displayCount(catalogSummary?.by_domain?.fintech, catalogSummaryState), tone: "qpv-text-warning" },
            { label: "E-Commerce", value: displayCount(catalogSummary?.by_domain?.ecommerce, catalogSummaryState), tone: "qpv-text-success" },
            { label: "Telecom", value: displayCount(catalogSummary?.by_domain?.telecom, catalogSummaryState), tone: "qpv-text-purple" },
            { label: "Platform Core", value: displayCount(catalogSummary?.by_domain?.platform, catalogSummaryState), tone: "qpv-text-secondary" },
          ].map((m, idx) => (
            <div
              key={idx}
              className="qpv-domain-metric"
            >
              <div className="qpv-domain-metric-label">{m.label}</div>
              <div className={`qpv-domain-metric-value ${m.value === "unavailable" ? "qpv-text-muted" : m.tone}`}>{m.value}</div>
            </div>
          ))}
        </div>

        {/* Latest stored CI run */}
        <div className="qpv-evidence-panel" data-testid="catalog-evidence-panel">
          <div className="qpv-evidence-row">
            <span className="qpv-evidence-title">
              📡 Latest stored CI run:{" "}
              {run ? <code>{runStamp(run)}</code> : latestEvidenceState === "loading" ? "\u2026" : "unavailable"}
            </span>
            {run && (
              <div className="qpv-evidence-stats">
                <span>
                  Passed:{" "}
                  <strong className={runTone}>
                    {run.passed_tests ?? "n/a"}/{run.total_tests}
                  </strong>
                </span>
                <span>Failed: <strong>{run.failed_tests ?? "n/a"}</strong></span>
                <span>Skipped: <strong>{run.skipped_tests ?? "n/a"}</strong></span>
                <span>Duration: <strong>{run.total_duration_sec != null ? `${run.total_duration_sec}s` : "n/a"}</strong></span>
                <span>Env: <strong>{run.environment ?? "n/a"}</strong></span>
              </div>
            )}
          </div>
        </div>

        {/* Filter & Search Bar */}
        <CatalogFilters qa={qa} />

        {/* Capabilities Table */}
        <CatalogTable qa={qa} />

        {/* Pagination Controls */}
        <CatalogPagination qa={qa} />
      </div>
    </div>
  );
}
