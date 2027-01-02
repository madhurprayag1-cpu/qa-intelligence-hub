import { displayCount } from "../../displayCount";
import type { QaPlatformState } from "../useQaPlatform";
import { storedRun } from "./qaPlatformFormat";

/** Sub-tab buttons of the QA section. */
export function QaSubNav({ qa }: { qa: QaPlatformState }) {
  const {
    qaSubTab,
    setQaSubTab,
    catalogSummary,
    catalogSummaryState,
    defectsState,
    defectsList,
    latestEvidence,
    latestEvidenceState,
  } = qa;
  return (
    <div className="subnav-tabs qpv-subnav">
      <button
        type="button"
        className={`subnav-btn ${qaSubTab === "tests" ? "active" : ""}`}
        aria-current={qaSubTab === "tests" ? "true" : undefined}
        onClick={() => setQaSubTab("tests")}
        data-testid="qa-subtab-tests"
      >
        📋 Test Explorer <span className="qpv-evidence-tab-count">({displayCount(storedRun(latestEvidence)?.total_tests, latestEvidenceState)})</span> · Evidence &amp; History
      </button>
      <button
        type="button"
        className={`subnav-btn ${qaSubTab === "runs" ? "active" : ""}`}
        aria-current={qaSubTab === "runs" ? "true" : undefined}
        onClick={() => setQaSubTab("runs")}
        data-testid="qa-subtab-runs"
      >
        🚀 Run Explorer
      </button>
      <button
        type="button"
        className={`subnav-btn ${qaSubTab === "overview" ? "active" : ""}`}
        aria-current={qaSubTab === "overview" ? "true" : undefined}
        onClick={() => setQaSubTab("overview")}
        data-testid="qa-subtab-overview"
      >
        🏛️ Architecture Overview
      </button>
      <button
        type="button"
        className={`subnav-btn ${qaSubTab === "defects" ? "active" : ""}`}
        aria-current={qaSubTab === "defects" ? "true" : undefined}
        onClick={() => setQaSubTab("defects")}
        data-testid="qa-subtab-defects"
      >
        🐛 Defect Engineering ({displayCount(defectsState === "ok" ? defectsList.length : null, defectsState)})
      </button>
      <button
        type="button"
        className={`subnav-btn ${qaSubTab === "ai" ? "active" : ""}`}
        aria-current={qaSubTab === "ai" ? "true" : undefined}
        onClick={() => setQaSubTab("ai")}
        data-testid="qa-subtab-ai"
      >
        🤖 AI & Rule-based Assistants
      </button>
      <button
        type="button"
        className={`subnav-btn ${qaSubTab === "gate" ? "active" : ""}`}
        aria-current={qaSubTab === "gate" ? "true" : undefined}
        onClick={() => setQaSubTab("gate")}
        data-testid="qa-subtab-gate"
      >
        🛡️ Quality Gate Simulation
      </button>
      <button
        type="button"
        className={`subnav-btn ${qaSubTab === "runner" ? "active" : ""}`}
        aria-current={qaSubTab === "runner" ? "true" : undefined}
        onClick={() => setQaSubTab("runner")}
        data-testid="qa-subtab-runner"
      >
        ⚡ Test Runner & Impact Simulator
      </button>
      <button
        type="button"
        className={`subnav-btn ${qaSubTab === "self-heal" ? "active" : ""}`}
        aria-current={qaSubTab === "self-heal" ? "true" : undefined}
        onClick={() => setQaSubTab("self-heal")}
        data-testid="qa-subtab-self-heal"
      >
        🩺 Locator Suggestion & Benchmark
      </button>
      <button
        type="button"
        className={`subnav-btn ${qaSubTab === "catalog" ? "active" : ""}`}
        aria-current={qaSubTab === "catalog" ? "true" : undefined}
        onClick={() => setQaSubTab("catalog")}
        data-testid="qa-subtab-catalog"
      >
        📚 Test Catalog ({displayCount(catalogSummary?.total_capabilities, catalogSummaryState)})
      </button>
      <button
        type="button"
        className={`subnav-btn ${qaSubTab === "value" ? "active" : ""}`}
        aria-current={qaSubTab === "value" ? "true" : undefined}
        onClick={() => setQaSubTab("value")}
        data-testid="qa-subtab-value"
      >
        📈 QA Value
      </button>
      <button
        type="button"
        className={`subnav-btn ${qaSubTab === "engineering" ? "active" : ""}`}
        aria-current={qaSubTab === "engineering" ? "true" : undefined}
        onClick={() => setQaSubTab("engineering")}
        data-testid="qa-subtab-engineering"
      >
        Engineering &amp; Release
      </button>
      <button
        type="button"
        className={`subnav-btn ${qaSubTab === "flow" ? "active" : ""}`}
        aria-current={qaSubTab === "flow" ? "true" : undefined}
        onClick={() => setQaSubTab("flow")}
        data-testid="qa-subtab-flow"
      >
        🧭 See the full flow
      </button>
    </div>
  );
}
