import { Suspense, lazy, useEffect } from "react";
import { useReadOnlyDemo } from "../components/ReadOnlyDemoContext";
import { SectionBanners, StatusBanner } from "../components/SectionBanners";
import { StaffSignIn } from "../components/StaffSignIn";
import type { AIProviderStatusData } from "../types";
import "./QaPlatformView.css";
import { DeliveryFlow } from "./platform/DeliveryFlow";
import { EngineeringOverview } from "./platform/EngineeringOverview";
import { QaAiTab } from "./platform/QaAiTab";
import { QaCatalogTab } from "./platform/QaCatalogTab";
import { QaDefectsTab } from "./platform/QaDefectsTab";
import { QaGateTab } from "./platform/QaGateTab";
import { QaOverviewTab } from "./platform/QaOverviewTab";
import { QaRunnerTab } from "./platform/QaRunnerTab";
import { QaSelfHealTab } from "./platform/QaSelfHealTab";
import { QaStatBanner } from "./platform/QaStatBanner";
import { QaSubNav } from "./platform/QaSubNav";
import type { QaPlatformState } from "./useQaPlatform";

// Each explorer loads its own code the first time its sub-tab opens.
const TestExplorerView = lazy(() =>
  import("../components/TestExplorerView").then((m) => ({ default: m.TestExplorerView }))
);
const RunExplorerView = lazy(() =>
  import("../components/RunExplorerView").then((m) => ({ default: m.RunExplorerView }))
);
const QaValueDashboardView = lazy(() =>
  import("../components/QaValueDashboardView").then((m) => ({ default: m.QaValueDashboardView }))
);

interface QaPlatformViewProps {
  qa: QaPlatformState;
  /** Live AI provider status, loaded by the shell for the header pill. */
  aiProviderStatus: AIProviderStatusData | null;
  /** Overrides the read-only demo flag from ReadOnlyDemoContext (tests, stories). */
  readOnlyDemo?: boolean;
}

/** QA Architecture & Quality Gates: catalog, explorers, rule-based assistants, quality gate, runner, locator suggestion. */
export function QaPlatformView({ qa, aiProviderStatus, readOnlyDemo: readOnlyDemoProp }: QaPlatformViewProps) {
  const readOnlyDemo = useReadOnlyDemo(readOnlyDemoProp);
  const { ensureLoaded, ensureSubTabData, syncQaSubTabToUrl, qaSubTab: openSubTab } = qa;
  // The section's data is fetched the first time it opens, not on page load.
  useEffect(() => {
    ensureLoaded();
  }, [ensureLoaded]);
  // The sub-tab lives in the URL; a sub-tab that needs data loads it when it opens.
  useEffect(() => {
    syncQaSubTabToUrl(openSubTab);
    ensureSubTabData(openSubTab);
  }, [ensureSubTabData, syncQaSubTabToUrl, openSubTab]);

  const { qaSubTab, setQaSubTab, selectedExplorerRunId, setSelectedExplorerRunId } = qa;

  return (
    <>
      {readOnlyDemo && (
        <StatusBanner tone="info" testId="qa-readonly-demo-banner">
          You&apos;re viewing the live demo. The catalogs, explorers, assistants, impact analysis and locator suggestion
          work. Actions that run jobs or save results (pipeline runner, test runner, benchmark, quality gate
          evaluation, payload pattern checker) are turned off to keep the demo safe for everyone; CI tests cover
          them. To see how a requirement reaches production, open &quot;See the full flow&quot;.
        </StatusBanner>
      )}
      <SectionBanners error={qa.error} successMsg={qa.successMsg} readOnlyBannerShown={readOnlyDemo} />
      {qa.staffSignInPrompt && (
        <StaffSignIn
          message={qa.staffSignInPrompt}
          onSignedIn={qa.handleStaffSignedIn}
          onCancel={qa.cancelStaffSignIn}
          testIdPrefix="qa-staff-signin"
        />
      )}
        <div className="fade-in qa-platform-view">
          {/* Top Stat Banner */}
          <QaStatBanner qa={qa} />

          {/* QA Sub-Navigation Tabs */}
          <QaSubNav qa={qa} />

          <Suspense fallback={null}>
            {/* SUBTAB: TEST EXECUTION EXPLORER (OBJECTIVE 2) */}
            {qaSubTab === "tests" && (
              <TestExplorerView
                onSelectRun={(runId) => {
                  setSelectedExplorerRunId(runId);
                  setQaSubTab("runs");
                }}
              />
            )}

            {/* SUBTAB: RUN & CAPABILITY EXPLORER (OBJECTIVE 3) */}
            {qaSubTab === "runs" && (
              <RunExplorerView
                initialRunId={selectedExplorerRunId}
              />
            )}

            {/* SUBTAB: QA VALUE METRICS (CI-generated qa-value-metrics.json) */}
            {qaSubTab === "value" && <QaValueDashboardView />}
          </Suspense>

          {/* SUBTAB 1: ARCHITECTURE OVERVIEW */}
          {qaSubTab === "overview" && <QaOverviewTab />}
          {qaSubTab === "engineering" && <EngineeringOverview qa={qa} />}
          {qaSubTab === "flow" && <DeliveryFlow />}

          {/* SUBTAB 2: DEFECT ENGINEERING CATALOG */}
          {qaSubTab === "defects" && <QaDefectsTab qa={qa} />}

          {/* SUBTAB 3: AI ENGINE & RULE-BASED ASSISTANTS */}
          {qaSubTab === "ai" && <QaAiTab qa={qa} readOnlyDemo={readOnlyDemo} />}

          {/* SUBTAB 4: RELEASE QUALITY GATE EVALUATOR */}
          {qaSubTab === "gate" && <QaGateTab qa={qa} readOnlyDemo={readOnlyDemo} />}

          {/* SUBTAB 5: TEST RUNNER & REGRESSION IMPACT SIMULATOR */}
          {qaSubTab === "runner" && <QaRunnerTab qa={qa} readOnlyDemo={readOnlyDemo} />}

          {/* SUBTAB 6: LOCATOR SUGGESTION & IN-PROCESS BENCHMARK */}
          {qaSubTab === "self-heal" && <QaSelfHealTab qa={qa} readOnlyDemo={readOnlyDemo} aiProviderStatus={aiProviderStatus} />}

          {/* SUBTAB 7: TEST CATALOG & STORED EVIDENCE */}
          {qaSubTab === "catalog" && <QaCatalogTab qa={qa} readOnlyDemo={readOnlyDemo} />}
        </div>
    </>
  );
}

export default QaPlatformView;
