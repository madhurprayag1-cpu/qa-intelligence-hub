import { Suspense, lazy } from "react";
import type { QaPlatformState } from "../useQaPlatform";
import { RagAssistantCard } from "./RagAssistantCard";
import { RcaAgentCard } from "./RcaAgentCard";
import { SecurityAuditCard } from "./SecurityAuditCard";

// The live LLM evaluation panel loads its own code the first time this sub-tab opens.
const LlmEvalView = lazy(() => import("../LlmEvalView").then((m) => ({ default: m.LlmEvalView })));

/** AI sub-tab: RAG assistant, the rule-based RCA and payload assistants, and the live LLM evaluation. */
export function QaAiTab({ qa, readOnlyDemo }: { qa: QaPlatformState; readOnlyDemo: boolean }) {
  return (
    <div className="fade-in qpv-stack-20">
      <p className="qpv-ai-note" data-testid="ai-offline-note">
        {qa.aiInfo && !qa.aiInfo.mock_active
          ? "Answers here come from a live AI provider."
          : "Answers here come from an offline demo model, not a live AI service."}
      </p>
      {/* RAG Knowledge Assistant */}
      <RagAssistantCard qa={qa} />

      {/* Defect RCA assistant (rules) */}
      <RcaAgentCard qa={qa} />

      {/* Payload pattern checker (rules) */}
      <SecurityAuditCard qa={qa} readOnlyDemo={readOnlyDemo} />

      {/* Live LLM evaluation results (committed report/history); loads when this sub-tab opens.
          Last on purpose: its code and data arrive late and change its height, and anything
          below it would move away from the user's click. */}
      <Suspense fallback={null}>
        <LlmEvalView hideWhenEmpty />
      </Suspense>
    </div>
  );
}
