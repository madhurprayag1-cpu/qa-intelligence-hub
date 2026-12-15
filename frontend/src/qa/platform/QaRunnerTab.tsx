import type { QaPlatformState } from "../useQaPlatform";
import { ImpactSimulatorCard } from "./ImpactSimulatorCard";
import { TestRunnerCard } from "./TestRunnerCard";

/** Test runner sub-tab: regression impact simulator and multi-layer test runner. */
export function QaRunnerTab({ qa, readOnlyDemo }: { qa: QaPlatformState; readOnlyDemo: boolean }) {
  return (
    <div className="fade-in qpv-column-24">
      {/* Section 1: PR Git Diff & Regression Impact Simulator */}
      <ImpactSimulatorCard qa={qa} />

      {/* Section 2: Interactive Multi-Layer Test Runner */}
      <TestRunnerCard qa={qa} readOnlyDemo={readOnlyDemo} />
    </div>
  );
}
