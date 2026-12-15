import type { OrchestratorPhase } from "../../api";
import { writeActionProps } from "../../components/ReadOnlyDemoContext";
import { displayCount } from "../../displayCount";
import type { QaPlatformState } from "../useQaPlatform";
import { CatalogFilters } from "./CatalogFilters";
import { CatalogPagination } from "./CatalogPagination";
import { CatalogTable } from "./CatalogTable";

/** Capability catalog sub-tab: orchestrator status, evidence snapshot, filters, table and paging. */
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
  } = qa;
  return (
    <div className="fade-in qpv-stack-24">
      {/* 1. Orchestrator & Live Status Header */}
      <div className="card">
        <div className="card-header qpv-catalog-header">
          <div>
            <div className="qpv-title-row">
              <h2 className="card-title qpv-m0">Master Capability Inventory & Structured Evidence Explorer</h2>
              <span className="badge badge-success qpv-badge-11">AGENTS.md §5, §11, §22 & §25</span>
            </div>
            <p className="card-subtitle">
              475 verified automated capabilities spanning 11 architecture layers and 5 industry domain packs with complete structured execution evidence.
            </p>
          </div>

          <div className="qpv-row-center-10">
            <button
              type="button"
              className="btn btn-secondary"
              onClick={() => void loadCatalogData(1)}
              disabled={catalogLoading}
            >
              {catalogLoading ? <span className="spinner" /> : "🔄 Refresh Inventory"}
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
                  <span className="spinner" /> Running Orchestrator Loop...
                </span>
              ) : (
                "🚀 Run Master Autonomous Loop"
              )}
            </button>
          </div>
        </div>

        {/* Orchestrator Run Banner (if triggered) */}
        {orchestratorReport && (
          <div
            className={`fade-in qpv-orchestrator-banner ${orchestratorReport.overall_status === "PRODUCTION_READY" ? "qpv-orchestrator-banner--ready" : "qpv-orchestrator-banner--blocked"}`}
          >
            <div className="qpv-row-between-mb8">
              <span className="qpv-verdict-title">
                Autonomous Run Verdict:{" "}
                <span className={orchestratorReport.overall_status === "PRODUCTION_READY" ? "qpv-text-success" : "qpv-text-danger"}>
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
                  className={`qpv-chip-phase ${p.status === "PASSED" ? "qpv-chip-phase--passed" : "qpv-chip-phase--failed"}`}
                >
                  {p.phase_name}: {p.status} ({Math.round(p.duration_ms)}ms)
                </span>
              ))}
            </div>
          </div>
        )}

        {/* Metrics Breakdown Grid */}
        <div className="qpv-domain-metrics">
          {[
            { label: "Total Capabilities", value: displayCount(catalogSummary?.total_capabilities, catalogSummaryState), tone: "qpv-text-primary-hover" },
            { label: "Airline NDC", value: displayCount(catalogSummary?.by_domain?.airline, catalogSummaryState), tone: "qpv-text-accent" },
            { label: "Healthcare HL7", value: displayCount(catalogSummary?.by_domain?.healthcare, catalogSummaryState), tone: "qpv-text-info" },
            { label: "FinTech ISO", value: displayCount(catalogSummary?.by_domain?.fintech, catalogSummaryState), tone: "qpv-text-warning" },
            { label: "E-Commerce", value: displayCount(catalogSummary?.by_domain?.ecommerce, catalogSummaryState), tone: "qpv-text-success" },
            { label: "Telecom", value: displayCount(catalogSummary?.by_domain?.telecom, catalogSummaryState), tone: "qpv-text-purple" },
            { label: "Platform Core", value: displayCount(catalogSummary?.by_domain?.platform, catalogSummaryState), tone: "qpv-text-secondary" },
          ].map((m, idx) => (
            <div
              key={idx}
              className="qpv-domain-metric"
            >
              <div className="qpv-domain-metric-label">{m.label}</div>
              <div className={`qpv-domain-metric-value ${m.tone}`}>{m.value}</div>
            </div>
          ))}
        </div>

        {/* Latest Structured Evidence Snapshot */}
        {latestEvidence && (
          <div className="qpv-evidence-panel">
            <div className="qpv-evidence-row">
              <span className="qpv-evidence-title">
                📡 Latest Structured Evidence Run: <code>{latestEvidence.run_id}</code>
              </span>
              <div className="qpv-evidence-stats">
                <span>Pass Rate: <strong className="qpv-text-success">{latestEvidence.pass_rate}%</strong></span>
                <span>Passed: <strong>{latestEvidence.passed_tests}/{latestEvidence.total_tests}</strong></span>
                <span>Duration: <strong>{latestEvidence.total_duration_sec}s</strong></span>
                <span>Env: <strong>{latestEvidence.environment}</strong></span>
              </div>
            </div>
          </div>
        )}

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
