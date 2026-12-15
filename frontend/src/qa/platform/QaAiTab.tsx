import { Suspense, lazy } from "react";
import type { QaPlatformState } from "../useQaPlatform";
import { RagAssistantCard } from "./RagAssistantCard";
import { RcaAgentCard } from "./RcaAgentCard";
import { SecurityAuditCard } from "./SecurityAuditCard";

// The live LLM evaluation panel loads its own code the first time this sub-tab opens.
const LlmEvalView = lazy(() => import("../LlmEvalView").then((m) => ({ default: m.LlmEvalView })));

/** AI sub-tab: live LLM evaluation, RAG assistant, RCA agent and security testing agent. */
export function QaAiTab({ qa, readOnlyDemo }: { qa: QaPlatformState; readOnlyDemo: boolean }) {
  return (
    <div className="fade-in qpv-stack-20">
      {/* Live LLM evaluation results (committed report/history); loads when this sub-tab opens */}
      <Suspense fallback={null}>
        <LlmEvalView />
      </Suspense>

      {/* RAG Knowledge Assistant */}
      <RagAssistantCard qa={qa} />

      {/* Defect RCA Agent */}
      <RcaAgentCard qa={qa} />

      {/* Security Testing Agent */}
      <SecurityAuditCard qa={qa} readOnlyDemo={readOnlyDemo} />
    </div>
  );
}
