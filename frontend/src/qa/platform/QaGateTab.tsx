import { writeActionProps } from "../../components/ReadOnlyDemoContext";
import type { QaPlatformState } from "../useQaPlatform";
import { GateRunHistory } from "./GateRunHistory";
import { gatePassRate } from "./qaPlatformFormat";

/** Release quality gate sub-tab: policy evaluator and its run history. */
export function QaGateTab({ qa, readOnlyDemo }: { qa: QaPlatformState; readOnlyDemo: boolean }) {
  const {
    gatePolicyName,
    setGatePolicyName,
    gateTotalTests,
    setGateTotalTests,
    gateFailedTests,
    setGateFailedTests,
    gateCriticalDefects,
    setGateCriticalDefects,
    gateContractFailures,
    setGateContractFailures,
    gateRagScore,
    setGateRagScore,
    handleEvaluateGate,
    gateLoading,
    gateResult,
  } = qa;
  return (
    <div className="card fade-in">
      <div className="card-header">
        <div>
          <h2 className="card-title">Release Quality Gate Simulation</h2>
          <p className="card-subtitle">
            Type example inputs to see what a gate policy would decide. The real release gate runs in CI on real reports.
          </p>
        </div>
      </div>

      <div className="qpv-gate-form-grid">
        <div className="form-group">
          <label className="form-label" htmlFor="gate-policy">
            Gate Policy Tier
          </label>
          <select
            id="gate-policy"
            className="form-control"
            value={gatePolicyName}
            onChange={(e) => setGatePolicyName(e.target.value)}
          >
            <option value="PRODUCTION_STRICT">PRODUCTION_STRICT (100% Pass, 0 Defects)</option>
            <option value="STAGING_STANDARD">STAGING_STANDARD (95% Pass, 1 Contract)</option>
            <option value="DEV_PR_FAST">DEV_PR_FAST (90% Pass, 2 Contract, 3 Flaky)</option>
          </select>
        </div>

        <div className="form-group">
          <label className="form-label" htmlFor="gate-total">
            Total Test Cases
          </label>
          <input
            id="gate-total"
            type="number"
            className="form-control"
            value={gateTotalTests}
            onChange={(e) => setGateTotalTests(Number(e.target.value))}
          />
        </div>

        <div className="form-group">
          <label className="form-label" htmlFor="gate-failed">
            Failed Tests
          </label>
          <input
            id="gate-failed"
            type="number"
            className="form-control"
            value={gateFailedTests}
            onChange={(e) => setGateFailedTests(Number(e.target.value))}
          />
        </div>

        <div className="form-group">
          <label className="form-label" htmlFor="gate-critical">
            Critical Defects
          </label>
          <input
            id="gate-critical"
            type="number"
            className="form-control"
            value={gateCriticalDefects}
            onChange={(e) => setGateCriticalDefects(Number(e.target.value))}
          />
        </div>

        <div className="form-group">
          <label className="form-label" htmlFor="gate-contract">
            Contract Failures
          </label>
          <input
            id="gate-contract"
            type="number"
            className="form-control"
            value={gateContractFailures}
            onChange={(e) => setGateContractFailures(Number(e.target.value))}
          />
        </div>

        <div className="form-group">
          <label className="form-label" htmlFor="gate-rag">
            RAG Groundedness (0 - 1.0)
          </label>
          <input
            id="gate-rag"
            type="number"
            step="0.05"
            min="0"
            max="1"
            className="form-control"
            value={gateRagScore}
            onChange={(e) => setGateRagScore(Number(e.target.value))}
          />
        </div>
      </div>

      <div className="qpv-actions-right">
        <button
          type="button"
          className="btn btn-primary"
          onClick={() => void handleEvaluateGate()}
          {...writeActionProps(readOnlyDemo, gateLoading)}
          data-testid="evaluate-gate-btn"
        >
          {gateLoading ? <span className="spinner" /> : "Evaluate Example Inputs ➔"}
        </button>
      </div>

      {gateResult && (
        <div
          className={`fade-in qpv-gate-result ${gateResult.passed ? "qpv-border-success" : "qpv-border-danger"}`}
          data-testid="gate-evaluation-result"
        >
          <div className="qpv-row-between-mb14">
            <span className={`qpv-gate-verdict ${gateResult.passed ? "qpv-text-success" : "qpv-text-danger"}`}>
              {gateResult.passed ? "✅ SIMULATION: RELEASE APPROVED" : "🚫 SIMULATION: RELEASE BLOCKED"}
            </span>
            <span className="qpv-gate-meta">
              Policy: <strong>{gateResult.policy_name}</strong> | Pass Rate:{" "}
              <strong>{gatePassRate(gateResult)}</strong>
            </span>
          </div>

          {gateResult.violations.length > 0 ? (
            <div>
              <div className="qpv-violations-title">
                Gate Policy Violations:
              </div>
              <ul className="qpv-violations-list">
                {gateResult.violations.map((v, i) => (
                  <li key={i} className="qpv-mb4">
                    {v}
                  </li>
                ))}
              </ul>
            </div>
          ) : (
            <p className="qpv-gate-approved-note">
              The typed inputs meet this policy. This is a simulation, not a release approval.
            </p>
          )}
        </div>
      )}

      {/* Stored simulations */}
      <GateRunHistory qa={qa} />
    </div>
  );
}
