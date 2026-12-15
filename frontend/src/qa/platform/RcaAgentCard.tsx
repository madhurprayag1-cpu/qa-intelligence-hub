import type { QaPlatformState } from "../useQaPlatform";

/** Defect RCA agent: analyses a failure log and shows the probable root cause. */
export function RcaAgentCard({ qa }: { qa: QaPlatformState }) {
  const {
    handleRunRCA,
    rcaLogInput,
    setRcaLogInput,
    rcaComponent,
    setRcaComponent,
    rcaLoading,
    rcaResult,
  } = qa;
  return (
    <div className="card">
      <div className="card-header">
        <div>
          <h2 className="card-title">Specialist Agent: Defect Root Cause Analysis (RCA)</h2>
          <p className="card-subtitle">
            Agentic failure diagnosis analyzing log traces, determining severity, and generating remediation strategies.
          </p>
        </div>
      </div>

      <form onSubmit={(e) => void handleRunRCA(e)}>
        <div className="form-group qpv-mb14">
          <label className="form-label" htmlFor="rca-log">
            Paste System / Execution Failure Log
          </label>
          <textarea
            id="rca-log"
            className="form-control qpv-mono-input"
            rows={3}
            value={rcaLogInput}
            onChange={(e) => setRcaLogInput(e.target.value)}
            data-testid="rca-log-input"
          />
        </div>

        <div className="qpv-row-between">
          <div className="qpv-row-center-10">
            <label className="form-label qpv-m0" htmlFor="rca-component">
              Component:
            </label>
            <select
              id="rca-component"
              className="form-control qpv-select-160"
              value={rcaComponent}
              onChange={(e) => setRcaComponent(e.target.value)}
            >
              <option value="payments">payments</option>
              <option value="bookings">bookings</option>
              <option value="search">search</option>
              <option value="rag">ai-rag</option>
            </select>
          </div>

          <button
            type="submit"
            className="btn btn-success"
            disabled={rcaLoading}
            data-testid="run-rca-btn"
          >
            {rcaLoading ? <span className="spinner" /> : "Run Defect RCA Diagnosis ➔"}
          </button>
        </div>
      </form>

      {rcaResult && (
        <div className="rag-result-box fade-in qpv-mt18" data-testid="rca-result-box">
          <div className="qpv-row-between-mb12">
            <span className="qpv-result-title">
              🔍 RCA Findings: {rcaResult.summary}
            </span>
            <span
              className={`severity-badge ${
                rcaResult.severity.toLowerCase() === "high"
                  ? "severity-high"
                  : "severity-medium"
              }`}
            >
              {rcaResult.severity} SEVERITY
            </span>
          </div>

          <div className="qpv-findings-grid">
            <div>
              <strong>Root Cause:</strong>{" "}
              <span className="qpv-text-secondary">{rcaResult.root_cause}</span>
            </div>
            <div>
              <strong>Affected Component:</strong>{" "}
              <code>{rcaResult.affected_component}</code>
            </div>
            <div>
              <strong>Recommended Fix:</strong>{" "}
              <span className="qpv-text-success">{rcaResult.recommended_fix}</span>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
