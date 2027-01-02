import type { AIProviderStatusData } from "../../types";

const PROVIDER_NAMES: Record<string, string> = {
  gemini: "Google Gemini",
  claude: "Anthropic Claude",
  openai: "OpenAI",
  mock: "Offline demo model",
};
const PROVIDER_ROLES: Record<string, string> = {
  mock: "Built-in example answers; used in tests and in this public demo",
};

/** AI provider diagnostics: the live provider status the shell loaded. */
export function ProviderDiagnosticsCard({ aiProviderStatus }: { aiProviderStatus: AIProviderStatusData }) {
  return (
    <div className="card">
      <div className="card-header">
        <div>
          <h2 className="card-title">🤖 AI Providers</h2>
          <p className="card-subtitle">
            One provider interface for Google Gemini, Anthropic Claude, OpenAI and the offline mock. Only the provider marked ACTIVE answers here; this demo uses the offline model.
          </p>
        </div>
        <span className={`qpv-mode-pill ${aiProviderStatus.current_mode === "LIVE_PROVIDER" ? "qpv-mode-pill--live" : "qpv-mode-pill--mock"}`}>
          {aiProviderStatus.current_mode === "LIVE_PROVIDER" ? "Live provider" : "Offline demo mode"}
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
                {PROVIDER_NAMES[providerKey] ?? providerKey}
              </strong>
              {aiProviderStatus.active_provider === providerKey && (
                <span className="qpv-badge-active">
                  ACTIVE
                </span>
              )}
            </div>
            <div className="qpv-provider-role">
              {PROVIDER_ROLES[providerKey] ?? pInfo.role}
            </div>
            <div className="qpv-badge-11">
              <span className={pInfo.configured ? "qpv-text-success" : "qpv-text-muted"}>
                {pInfo.configured ? "✓ Configured" : "○ Not connected"}
              </span>
            </div>
          </div>
        ))}
      </div>
    </div>
  );
}
