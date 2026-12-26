import type { AIProviderStatusData } from "../../types";
import type { QaPlatformState } from "../useQaPlatform";
import { ProviderDiagnosticsCard } from "./ProviderDiagnosticsCard";
import { SelfHealCard } from "./SelfHealCard";
import { StressBenchmarkCard } from "./StressBenchmarkCard";

/** Locator sub-tab: locator suggestion, in-process benchmark and AI provider diagnostics. */
export function QaSelfHealTab({
  qa,
  readOnlyDemo,
  aiProviderStatus,
}: {
  qa: QaPlatformState;
  readOnlyDemo: boolean;
  aiProviderStatus: AIProviderStatusData | null;
}) {
  return (
    <div className="fade-in qpv-stack-24">
      {/* 1. Rule-based locator suggestion */}
      <SelfHealCard qa={qa} />

      {/* 2. In-process benchmark */}
      <StressBenchmarkCard qa={qa} readOnlyDemo={readOnlyDemo} />

      {/* 3. AI Provider Diagnostic Matrix */}
      {aiProviderStatus && (
        <ProviderDiagnosticsCard aiProviderStatus={aiProviderStatus} />
      )}
    </div>
  );
}
