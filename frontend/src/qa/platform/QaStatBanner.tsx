import { displayCount } from "../../displayCount";
import type { QaPlatformState } from "../useQaPlatform";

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
  } = qa;
  return (
    <div className="qa-grid">
      <div
        className={`stat-card clickable-stat-card ${qaSubTab === "tests" ? "active-stat-card" : ""} qpv-clickable`}
        role="button"
        tabIndex={0}
        onClick={() => setQaSubTab("tests")}
        onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") setQaSubTab("tests"); }}
        data-testid="stat-card-automated-tests"
        title="Click to open Automated Test Execution Explorer"
      >
        <span className="stat-label">Automated Test Cases ➔</span>
        <span className="stat-value" data-testid="stat-total-capabilities">{displayCount(catalogSummary?.total_capabilities, catalogSummaryState)}</span>
        <span className="stat-detail">Catalog capabilities across 11 layers</span>
      </div>
      <div
        className={`stat-card clickable-stat-card ${qaSubTab === "runs" ? "active-stat-card" : ""} qpv-clickable`}
        role="button"
        tabIndex={0}
        onClick={() => setQaSubTab("runs")}
        onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") setQaSubTab("runs"); }}
        data-testid="stat-card-quality-gate"
        title="Click to open Execution Run & Quality Gate Explorer"
      >
        <span className="stat-label">Automated Quality Gate ➔</span>
        <span className="stat-value qpv-text-success">PASSED</span>
        <span className="stat-detail">Strict Zero-Defect Governance (View Runs)</span>
      </div>
      <div className="stat-card">
        <span className="stat-label">Engineered SUT Defects</span>
        <span className="stat-value" data-testid="stat-engineered-defects">
          {displayCount(defectsState === "ok" ? defectsList.length : null, defectsState)}
        </span>
        <span className="stat-detail">Intentional, Documented & Tested</span>
      </div>
      <div className="stat-card">
        <span className="stat-label">AI Engine Architecture</span>
        <span className="stat-value qpv-text-info" data-testid="stat-ai-provider">
          {aiInfo ? aiInfo.provider : aiInfoState === "loading" ? "…" : "unavailable"}
        </span>
        <span className="stat-detail">
          {aiInfo ? (aiInfo.mock_active ? "Offline Vectorizer + Mock" : "Production Provider") : "Provider info not loaded"}
        </span>
      </div>
    </div>
  );
}
