import { displayCount } from "../../displayCount";
import type { QaPlatformState } from "../useQaPlatform";

/** Sub-tab buttons of the QA section. */
export function QaSubNav({ qa }: { qa: QaPlatformState }) {
  const { qaSubTab, setQaSubTab, catalogSummary, catalogSummaryState, defectsState, defectsList } = qa;
  return (
    <div className="subnav-tabs">
      <button
        type="button"
        className={`subnav-btn ${qaSubTab === "tests" ? "active" : ""}`}
        onClick={() => setQaSubTab("tests")}
        data-testid="qa-subtab-tests"
      >
        📋 Test Explorer ({displayCount(catalogSummary?.total_capabilities, catalogSummaryState)})
      </button>
      <button
        type="button"
        className={`subnav-btn ${qaSubTab === "runs" ? "active" : ""}`}
        onClick={() => setQaSubTab("runs")}
        data-testid="qa-subtab-runs"
      >
        🚀 Run Explorer
      </button>
      <button
        type="button"
        className={`subnav-btn ${qaSubTab === "overview" ? "active" : ""}`}
        onClick={() => setQaSubTab("overview")}
        data-testid="qa-subtab-overview"
      >
        🏛️ Architecture Overview
      </button>
      <button
        type="button"
        className={`subnav-btn ${qaSubTab === "defects" ? "active" : ""}`}
        onClick={() => setQaSubTab("defects")}
        data-testid="qa-subtab-defects"
      >
        🐛 Defect Engineering ({displayCount(defectsState === "ok" ? defectsList.length : null, defectsState)})
      </button>
      <button
        type="button"
        className={`subnav-btn ${qaSubTab === "ai" ? "active" : ""}`}
        onClick={() => setQaSubTab("ai")}
        data-testid="qa-subtab-ai"
      >
        🤖 AI & RCA Assistant
      </button>
      <button
        type="button"
        className={`subnav-btn ${qaSubTab === "gate" ? "active" : ""}`}
        onClick={() => setQaSubTab("gate")}
        data-testid="qa-subtab-gate"
      >
        🛡️ Release Quality Gate
      </button>
      <button
        type="button"
        className={`subnav-btn ${qaSubTab === "runner" ? "active" : ""}`}
        onClick={() => setQaSubTab("runner")}
        data-testid="qa-subtab-runner"
      >
        ⚡ Test Runner & Impact Simulator
      </button>
      <button
        type="button"
        className={`subnav-btn ${qaSubTab === "self-heal" ? "active" : ""}`}
        onClick={() => setQaSubTab("self-heal")}
        data-testid="qa-subtab-self-heal"
      >
        🩺 Self-Healing UI & Stress Benchmarking
      </button>
      <button
        type="button"
        className={`subnav-btn ${qaSubTab === "catalog" ? "active" : ""}`}
        onClick={() => setQaSubTab("catalog")}
        data-testid="qa-subtab-catalog"
      >
        📚 Capability Catalog & Evidence ({displayCount(catalogSummary?.total_capabilities, catalogSummaryState)})
      </button>
      <button
        type="button"
        className={`subnav-btn ${qaSubTab === "value" ? "active" : ""}`}
        onClick={() => setQaSubTab("value")}
        data-testid="qa-subtab-value"
      >
        📈 QA Value
      </button>
    </div>
  );
}
