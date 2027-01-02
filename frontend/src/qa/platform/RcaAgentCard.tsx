import type { QaPlatformState } from "../useQaPlatform";

/** Rule-based RCA assistant: matches a failure log against fixed rules and shows the probable cause. */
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
          <h2 className="card-title">RCA Assistant (rule-based root cause analysis)</h2>
          <p className="card-subtitle">
            Matches the pasted log against fixed rules (no LLM) and suggests a probable cause, a severity and a next step.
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
            {rcaLoading ? <span className="spinner" role="img" aria-label="Loading" /> : "Run RCA Assistant ➔"}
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
              <strong>Probable Cause:</strong>{" "}
              <span className="qpv-text-secondary">{rcaResult.root_cause}</span>
            </div>
            <div>
              <strong>Affected Component:</strong>{" "}
              <code>{rcaResult.affected_component}</code>
            </div>
            <div>
              <strong>Recommended Fix:</strong>{" "}
              <span className="qpv-text-secondary">{rcaResult.recommended_fix}</span>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
