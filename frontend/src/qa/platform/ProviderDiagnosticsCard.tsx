import type { AIProviderStatusData } from "../../types";

/** AI provider diagnostics: the live provider status the shell loaded. */
export function ProviderDiagnosticsCard({ aiProviderStatus }: { aiProviderStatus: AIProviderStatusData }) {
  return (
    <div className="card">
      <div className="card-header">
        <div>
          <h2 className="card-title">🤖 AI Provider-Independent Abstraction Matrix</h2>
          <p className="card-subtitle">
            Adheres to AGENTS.md Section 4: Decoupled provider layer supporting runtime switching between Google Gemini, Anthropic Claude, OpenAI, and Hermetic Mock.
          </p>
        </div>
        <span className={`qpv-mode-pill ${aiProviderStatus.current_mode === "LIVE_PROVIDER" ? "qpv-mode-pill--live" : "qpv-mode-pill--mock"}`}>
          {aiProviderStatus.current_mode}
        </span>
      </div>

      <div className="qpv-provider-grid">
        {Object.entries(aiProviderStatus.providers).map(([providerKey, pInfo]) => (
          <div
            key={providerKey}
            className={`qpv-provider-card ${aiProviderStatus.active_provider === providerKey ? "qpv-border-active" : "qpv-border-subtle"}`}
          >
            <div className="qpv-row-between-mb8">
              <strong className="qpv-provider-name">
                {providerKey}
              </strong>
              {aiProviderStatus.active_provider === providerKey && (
                <span className="qpv-badge-active">
                  ACTIVE
                </span>
              )}
            </div>
            <div className="qpv-provider-role">
              {pInfo.role}
            </div>
            <div className="qpv-badge-11">
              <span className={pInfo.configured ? "qpv-text-success" : "qpv-text-muted"}>
                {pInfo.configured ? "✓ Configured" : "○ Offline / Unconfigured"}
              </span>
            </div>
          </div>
        ))}
      </div>
    </div>
  );
}
