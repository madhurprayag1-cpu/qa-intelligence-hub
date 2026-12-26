import { AsyncBoundary, EmptyState } from "../../components/DataState";
import { formatDateTime } from "../../format";
import type { QaPlatformState } from "../useQaPlatform";
import { gatePassRate, signalText } from "./qaPlatformFormat";

/** Stored quality gate simulations, newest first. */
export function GateRunHistory({ qa }: { qa: QaPlatformState }) {
  const { refreshHistoricalRuns, historicalRunsState, historicalRuns } = qa;
  return (
    <div className="qpv-mt24">
      <div className="qpv-row-between-mb12">
        <div>
          <h3 className="qpv-history-title">📜 Gate Simulation History</h3>
          <p className="qpv-text-sm-secondary">
            Each row is a simulation with typed inputs, not a CI result or a release decision.
          </p>
        </div>
        <button
          type="button"
          className="btn btn-secondary qpv-btn-sm"
          onClick={() => void refreshHistoricalRuns()}
        >
          🔄 Refresh
        </button>
      </div>

      <AsyncBoundary
        loading={historicalRunsState === "loading" && historicalRuns.length === 0}
        error={
          historicalRunsState === "error" && historicalRuns.length === 0
            ? "The gate simulation history could not be loaded."
            : null
        }
        empty={historicalRuns.length === 0}
        loadingLabel="Loading the gate simulation history…"
        loadingTestId="gate-history-loading"
        errorTitle="Simulation history unavailable"
        errorTestId="gate-history-error"
        onRetry={() => void refreshHistoricalRuns()}
        emptyFallback={
          <EmptyState className="qpv-empty-panel" testId="gate-history-empty">
            No simulations recorded yet. Evaluate the inputs above to add one.
          </EmptyState>
        }
      >
        {/* Scrolls sideways on a phone and holds nothing focusable, so the box itself takes the focus. */}
        {/* eslint-disable-next-line jsx-a11y/no-noninteractive-tabindex */}
        <div className="qpv-scroll-x" role="region" aria-label="Gate simulation history" tabIndex={0}>
          <table className="qpv-history-table">
            <thead>
              <tr className="qpv-table-head-row">
                <th className="qpv-cell-lg">Run ID</th>
                <th className="qpv-cell-lg">Policy</th>
                <th className="qpv-cell-lg">Verdict</th>
                <th className="qpv-cell-lg">Pass Rate</th>
                <th className="qpv-cell-lg">Tests</th>
                <th className="qpv-cell-lg">Critical Defects</th>
                <th className="qpv-cell-lg">Contract Failures</th>
                <th className="qpv-cell-lg">RAG Score</th>
                <th className="qpv-cell-lg">Evaluated At</th>
              </tr>
            </thead>
            <tbody>
              {historicalRuns.map((r, idx) => (
                <tr key={r.run_id ?? idx} className="qpv-table-row">
                  <td className="qpv-cell-lg-id">
                    {r.run_id ?? "-"}
                  </td>
                  <td className="qpv-cell-lg">
                    <span className="qpv-chip-tag">
                      {r.policy_name}
                    </span>
                  </td>
                  <td className="qpv-cell-lg">
                    <span className={`qpv-chip-verdict ${r.passed ? "qpv-chip-verdict--ok" : "qpv-chip-verdict--bad"}`}>
                      {r.passed ? "APPROVED (simulation)" : "BLOCKED (simulation)"}
                    </span>
                  </td>
                  <td className="qpv-cell-lg-strong">
                    {gatePassRate(r)}
                  </td>
                  <td className="qpv-cell-lg">
                    {r.passed_tests}/{r.total}
                  </td>
                  <td className={`qpv-cell-lg ${Number(r.signals?.critical_defects ?? 0) > 0 ? "qpv-text-danger" : "qpv-text-secondary"}`}>
                    {signalText(r.signals?.critical_defects)}
                  </td>
                  <td className={`qpv-cell-lg ${Number(r.signals?.contract_failures ?? 0) > 0 ? "qpv-text-warning" : "qpv-text-secondary"}`}>
                    {signalText(r.signals?.contract_failures)}
                  </td>
                  <td className="qpv-cell-lg">
                    {r.signals?.rag_groundedness_score != null ? `${(Number(r.signals.rag_groundedness_score) * 100).toFixed(0)}%` : "N/A"}
                  </td>
                  <td className="qpv-cell-lg-time">
                    {formatDateTime(r.evaluated_at, { withSeconds: true })}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </AsyncBoundary>
    </div>
  );
}
