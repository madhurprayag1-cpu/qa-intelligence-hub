import { writeActionProps } from "../../components/ReadOnlyDemoContext";
import type { TestRunnerSpecResult } from "../../types";
import type { QaPlatformState } from "../useQaPlatform";
import { GATE_POLICIES, countsResult, gatePolicyLabel } from "./qaPlatformFormat";

/** Simulated test runner with its example results and the template release summary (staff only). */
export function TestRunnerCard({ qa, readOnlyDemo }: { qa: QaPlatformState; readOnlyDemo: boolean }) {
  const {
    selectedLayer,
    setSelectedLayer,
    qaLayers,
    qaLayersState,
    gatePolicyName,
    setGatePolicyName,
    handleExecuteTestRunner,
    testRunnerLoading,
    testRunnerResult,
    handleGenerateReleaseReport,
    reportLoading,
    releaseReport,
  } = qa;
  // The runner answers no skipped count: what is neither passed nor failed was skipped.
  const result = testRunnerResult && countsResult({
    ...testRunnerResult,
    skipped_tests: testRunnerResult.total_tests - testRunnerResult.passed_tests - testRunnerResult.failed_tests,
  });
  const fullPass = result?.tone === "qpv-text-success";
  const gate = testRunnerResult?.quality_gate;
  return (
    <div className="card">
      <div className="card-header">
        <div>
          <div className="qpv-title-row">
            <h2 className="card-title qpv-m0">Simulated Test Runner</h2>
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
              {qaLayers.length > 0
                ? `⚡ All ${qaLayers.length} demo layers (${qaLayers.reduce((total, layer) => total + layer.test_count, 0)} example results)`
                : qaLayersState === "loading"
                  ? "Loading layers\u2026"
                  : "All demo layers (layer list unavailable)"}
            </option>
            {qaLayers.map((l) => (
              <option key={l.id} value={l.id}>
                {l.name} ({l.test_count} example results) · {l.layer_type}
              </option>
            ))}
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
            {GATE_POLICIES.map((policy) => (
              <option key={policy.name} value={policy.name}>{gatePolicyLabel(policy)}</option>
            ))}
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
              <span className="spinner" role="img" aria-label="Loading" /> Generating results...
            </span>
          ) : (
            "▶️ Run Simulation"
          )}
        </button>
      </div>

      {/* Execution Results Summary */}
      {testRunnerResult && (
        <div className="qpv-mt16">
          <div className="qa-grid qpv-mb16">
            <div className="stat-card">
              <span className="stat-label">Example Results</span>
              <span className="stat-value">{testRunnerResult.total_tests}</span>
              <span className="stat-detail">Layer: {selectedLayer.toUpperCase()}</span>
            </div>
            <div className="stat-card">
              <span className="stat-label">Passed (Simulated)</span>
              <span className={`stat-value ${result?.tone ?? "qpv-text-muted"}`}>
                {testRunnerResult.passed_tests}
              </span>
              <span className="stat-detail">
                {!result ? "No usable test counts" : result.label === "PASSED" || result.label === "FAILED" ? result.detail : result.label}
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
              {/* A policy can accept a run with failed or skipped tests; only a full pass is green. */}
              <span
                className={`stat-value ${!gate ? "qpv-text-muted" : !gate.passed ? "qpv-text-danger" : fullPass ? "qpv-text-success" : "qpv-text-secondary"}`}
                data-testid="runner-gate-status"
              >
                {gate?.status || "unavailable"}
              </span>
              <span className="stat-detail">
                {gate?.run_id ? `Run: ${gate.run_id}` : "Simulated, not saved"}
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
                      <span className={t.status === "PASSED" ? "qpv-status-passed" : "qpv-status-other"}>
                        {t.status} (simulated)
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
                📑 Template Release Summary (rules, no LLM)
              </h3>
              <p className="qpv-report-subtitle">
                Fills a fixed text template with the simulated results. It is not a release approval.
              </p>
            </div>
            <button
              type="button"
              className="btn btn-secondary qpv-btn-report"
              onClick={() => void handleGenerateReleaseReport()}
              disabled={reportLoading}
              data-testid="generate-release-report-btn"
            >
              {reportLoading ? "Filling template..." : "Generate Template Release Summary"}
            </button>
          </div>

          {releaseReport && (
            <div className="qpv-report-panel">
              <div className="qpv-report-header">
                <span className="qpv-report-status">
                  Template Release Summary Generated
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
