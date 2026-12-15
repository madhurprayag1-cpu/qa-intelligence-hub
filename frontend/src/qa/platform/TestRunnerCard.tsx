import { writeActionProps } from "../../components/ReadOnlyDemoContext";
import type { TestRunnerSpecResult } from "../../types";
import type { QaPlatformState } from "../useQaPlatform";

/** Multi-layer test runner with its results and the advisory release report (staff only). */
export function TestRunnerCard({ qa, readOnlyDemo }: { qa: QaPlatformState; readOnlyDemo: boolean }) {
  const {
    selectedLayer,
    setSelectedLayer,
    qaLayers,
    gatePolicyName,
    setGatePolicyName,
    handleExecuteTestRunner,
    testRunnerLoading,
    testRunnerResult,
    handleGenerateReleaseReport,
    reportLoading,
    releaseReport,
  } = qa;
  return (
    <div className="card">
      <div className="card-header">
        <div>
          <div className="qpv-title-row">
            <h2 className="card-title qpv-m0">Interactive Automated Test Runner</h2>
            <span className="badge badge-warning qpv-badge-11" data-testid="test-runner-simulated-badge">Simulated demo</span>
          </div>
          <p className="card-subtitle">
            Simulated demo: returns generated example results for the selected layer. It does not run the real test suite; real results come from CI (see Test Explorer).
          </p>
        </div>
      </div>

      <div className="qpv-runner-form-grid">
        <div>
          <label htmlFor="test-runner-layer" className="qpv-runner-label">
            Select Test Layer:
          </label>
          <select
            id="test-runner-layer"
            value={selectedLayer}
            onChange={(e) => setSelectedLayer(e.target.value)} className="qpv-runner-select"
          >
            <option value="all">
              ⚡ All {qaLayers.length || 9} Layers (
              {qaLayers.length > 0
                ? qaLayers.reduce((total, layer) => total + layer.test_count, 0)
                : 140} Tests Complete Suite)
            </option>
            {qaLayers.length > 0 ? (
              qaLayers.map((l) => (
                <option key={l.id} value={l.id}>
                  {l.name} ({l.test_count} tests) — {l.layer_type}
                </option>
              ))
            ) : (
              <>
                <option value="database">🗄️ Database Invariants (10 tests)</option>
                <option value="regression">🔄 Regression Selector (12 tests)</option>
                <option value="contract">📜 OpenAPI Contract (5 tests)</option>
                <option value="unit">⚙️ Unit & Quality Gate (22 tests)</option>
                <option value="api">🔌 REST API Suite (41 tests)</option>
                <option value="security">🛡️ Security & RBAC (15 tests)</option>
                <option value="ai">🤖 AI & RAG Platform (22 tests)</option>
                <option value="agents">🕵️ Specialist Agents (10 tests)</option>
                <option value="performance">⚡ Performance Benchmarks (3 tests)</option>
              </>
            )}
          </select>
        </div>

        <div>
          <label htmlFor="gate-policy-select" className="qpv-runner-label">
            Target Quality Gate Policy:
          </label>
          <select
            id="gate-policy-select"
            value={gatePolicyName}
            onChange={(e) => setGatePolicyName(e.target.value)} className="qpv-runner-select"
          >
            <option value="PRODUCTION_STRICT">PRODUCTION_STRICT (100% Pass, 0 Defect, RAG ≥ 0.85)</option>
            <option value="STAGING_STANDARD">STAGING_STANDARD (≥ 95% Pass, ≤ 1 Defect, RAG ≥ 0.75)</option>
            <option value="DEV_PR_FAST">DEV_PR_FAST (≥ 90% Pass, Fast Gate)</option>
          </select>
        </div>

        <button
          type="button"
          className="btn btn-primary qpv-btn-run-suite"
          onClick={() => void handleExecuteTestRunner()}
          {...writeActionProps(readOnlyDemo, testRunnerLoading)}
          data-testid="run-test-suite-btn"
        >
          {testRunnerLoading ? (
            <span className="qpv-inline-row-8">
              <span className="spinner" /> Executing Suite...
            </span>
          ) : (
            "▶️ Run Test Suite"
          )}
        </button>
      </div>

      {/* Execution Results Summary */}
      {testRunnerResult && (
        <div className="qpv-mt16">
          <div className="qa-grid qpv-mb16">
            <div className="stat-card">
              <span className="stat-label">Total Executed</span>
              <span className="stat-value">{testRunnerResult.total_tests}</span>
              <span className="stat-detail">Layer: {selectedLayer.toUpperCase()}</span>
            </div>
            <div className="stat-card">
              <span className="stat-label">Passed Tests</span>
              <span className="stat-value qpv-text-success">
                {testRunnerResult.passed_tests}
              </span>
              <span className="stat-detail">
                {testRunnerResult.total_tests > 0
                  ? `${Math.round((testRunnerResult.passed_tests / testRunnerResult.total_tests) * 100)}% simulated pass rate`
                  : "No simulated tests"}
              </span>
            </div>
            <div className="stat-card">
              <span className="stat-label">Suite Duration</span>
              <span className="stat-value qpv-text-info">
                {testRunnerResult.duration_ms}ms
              </span>
              <span className="stat-detail">Simulated run</span>
            </div>
            <div className="stat-card">
              <span className="stat-label">Quality Gate Status</span>
              <span className={`stat-value ${testRunnerResult.quality_gate?.passed ? "qpv-text-success" : "qpv-text-danger"}`}>
                {testRunnerResult.quality_gate?.status || "PASSED"}
              </span>
              <span className="stat-detail">
                {testRunnerResult.quality_gate?.run_id ? `Run: ${testRunnerResult.quality_gate.run_id}` : "Audited"}
              </span>
            </div>
          </div>

          {/* Test Items Table */}
          <div className="qpv-results-scroll">
            <table className="qpv-results-table">
              <thead className="qpv-results-head">
                <tr className="qpv-table-head-row">
                  <th className="qpv-cell-md">Test ID</th>
                  <th className="qpv-cell-md">Test Specification Name</th>
                  <th className="qpv-cell-md">Layer</th>
                  <th className="qpv-cell-md">Duration</th>
                  <th className="qpv-cell-md">Status</th>
                </tr>
              </thead>
              <tbody>
                {testRunnerResult.results?.map((t: TestRunnerSpecResult) => (
                  <tr key={t.id} className="qpv-table-row">
                    <td className="qpv-cell-sm-id">
                      {t.id}
                    </td>
                    <td className="qpv-cell-sm-name">{t.name}</td>
                    <td className="qpv-cell-sm">
                      <span className="qpv-chip-layer">
                        {t.layer}
                      </span>
                    </td>
                    <td className="qpv-cell-sm-muted">{t.duration_ms}ms</td>
                    <td className="qpv-cell-sm">
                      <span className="qpv-status-passed">
                        ✓ {t.status}
                      </span>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          {/* Advisory Release Report Button & Output */}
          <div className="qpv-row-between-mb12">
            <div>
              <h3 className="qpv-report-title">
                🤖 Specialist Reporting Agent (AGENTS.md Section 6)
              </h3>
              <p className="qpv-report-subtitle">
                Summarize demo test telemetry. This report does not verify or authorize a release.
              </p>
            </div>
            <button
              type="button"
              className="btn btn-secondary qpv-btn-report"
              onClick={() => void handleGenerateReleaseReport()}
              disabled={reportLoading}
              data-testid="generate-release-report-btn"
            >
              {reportLoading ? "Synthesizing Report..." : "📑 Generate Advisory Release Report"}
            </button>
          </div>

          {releaseReport && (
            <div className="qpv-report-panel">
              <div className="qpv-report-header">
                <span className="qpv-report-status">
                  Advisory Release Report Generated
                </span>
                <span className="qpv-report-run-id">
                  Run ID: {releaseReport.run_id}
                </span>
              </div>
              <pre data-testid="release-advisory-report" className="qpv-report-body">
                {releaseReport.report_markdown}
              </pre>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
