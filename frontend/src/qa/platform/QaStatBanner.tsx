import { displayCount } from "../../displayCount";
import { onActivationKey } from "../../utils/keyboard";
import type { QaPlatformState } from "../useQaPlatform";
import { latestRunResult, layerCount, runStamp, storedRun } from "./qaPlatformFormat";

/** Top stat cards of the QA section; the test and run cards open their explorers. */
export function QaStatBanner({ qa }: { qa: QaPlatformState }) {
  const {
    qaSubTab,
    setQaSubTab,
    catalogSummary,
    catalogSummaryState,
    defectsState,
    defectsList,
    aiInfo,
    aiInfoState,
    latestEvidence,
    latestEvidenceState,
  } = qa;
  const layers = layerCount(catalogSummary);
  const run = storedRun(latestEvidence);
  const result = latestRunResult(latestEvidence, latestEvidenceState);
  return (
    <div className="qa-grid">
      <div
        className={`stat-card clickable-stat-card ${qaSubTab === "tests" ? "active-stat-card" : ""} qpv-clickable`}
        role="button"
        tabIndex={0}
        onClick={() => setQaSubTab("tests")}
        onKeyDown={onActivationKey(() => setQaSubTab("tests"))}
        data-testid="stat-card-automated-tests"
        title="Click to open Automated Test Execution Explorer"
      >
        <span className="stat-label">Automated Test Cases ➔</span>
        <span className="stat-value" data-testid="stat-total-capabilities">{displayCount(catalogSummary?.total_capabilities, catalogSummaryState)}</span>
        <span className="stat-detail">{layers ? `Catalog entries in ${layers} layers` : "Catalog entries"}</span>
      </div>
      <div
        className={`stat-card clickable-stat-card ${qaSubTab === "runs" ? "active-stat-card" : ""} qpv-clickable`}
        role="button"
        tabIndex={0}
        onClick={() => setQaSubTab("runs")}
        onKeyDown={onActivationKey(() => setQaSubTab("runs"))}
        data-testid="stat-card-quality-gate"
        title="Click to open the Run Explorer"
      >
        <span className="stat-label">Latest Stored CI Run ➔</span>
        <span className={`stat-value ${result.tone} ${result.label.includes(" ") ? "qpv-stat-sentence" : ""}`} data-testid="stat-latest-run-result">{result.label}</span>
        <span className="stat-detail qpv-run-detail">{result.detail}</span>
        {/* Always there: a line that appears late pushes the sub-tabs down, away from the user's tap. */}
        <span className="stat-detail qpv-run-stamp" data-testid={run ? "stat-latest-run-stamp" : undefined}>
          {run && runStamp(run)}
        </span>
      </div>
      <div className="stat-card">
        <span className="stat-label">Engineered SUT Defects</span>
        <span className="stat-value" data-testid="stat-engineered-defects">
          {displayCount(defectsState === "ok" ? defectsList.length : null, defectsState)}
        </span>
        <span className="stat-detail">Airline demo only, switched on per request</span>
      </div>
      <div className="stat-card">
        <span className="stat-label">AI Provider</span>
        <span className="stat-value qpv-text-info" data-testid="stat-ai-provider">
          {aiInfo ? aiInfo.provider : aiInfoState === "loading" ? "…" : "unavailable"}
        </span>
        <span className="stat-detail">
          {aiInfo ? (aiInfo.mock_active ? "Offline mock, no live model" : "Live provider") : "Provider info not loaded"}
        </span>
      </div>
    </div>
  );
}
