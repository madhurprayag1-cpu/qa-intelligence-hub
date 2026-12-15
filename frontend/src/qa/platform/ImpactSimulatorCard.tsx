import type { QaPlatformState } from "../useQaPlatform";

/** PR diff regression impact simulator: maps changed files to the tests worth running. */
export function ImpactSimulatorCard({ qa }: { qa: QaPlatformState }) {
  const {
    prDiffPreset,
    setPrDiffPreset,
    handleCalculateImpact,
    impactLoading,
    customDiffInput,
    setCustomDiffInput,
    regressionPlan,
  } = qa;
  return (
    <div className="card">
      <div className="card-header">
        <div>
          <div className="qpv-title-row">
            <h2 className="card-title qpv-m0">Intelligent Regression Impact Selector</h2>
            <span className="badge badge-info qpv-badge-11">AGENTS.md §5 & §12</span>
          </div>
          <p className="card-subtitle">
            Simulate Pull Request code diffs to automatically calculate minimal impacted test suites and Playwright E2E specs without running redundant tests.
          </p>
        </div>
      </div>

      {/* Preset Buttons */}
      <div className="qpv-mb16">
        <span id="impact-preset-label" className="qpv-field-heading">
          Choose Simulated PR Diff Preset:
        </span>
        <div role="group" aria-labelledby="impact-preset-label" className="qpv-wrap-row-8">
          {[
            { id: "PAYMENTS_3DS", label: "💳 Payments & 3DS PR" },
            { id: "DATABASE_SCHEMA", label: "🗄️ Database & Schema PR" },
            { id: "SECURITY_AUTH", label: "🛡️ Security & Auth PR" },
            { id: "AI_RAG_PIPELINE", label: "🤖 AI & RAG Pipeline PR" },
            { id: "FULL_PLATFORM", label: "🚀 Full Platform PR" },
          ].map((preset) => (
            <button
              key={preset.id}
              type="button"
              className={`btn ${prDiffPreset === preset.id ? "btn-primary" : "btn-secondary"} qpv-preset-btn`}
              onClick={() => {
                setPrDiffPreset(preset.id);
                void handleCalculateImpact(preset.id);
              }}
            >
              {preset.label}
            </button>
          ))}
        </div>
      </div>

      {/* Custom Changed Files Textarea */}
      <div className="qpv-mb16">
        <div className="qpv-row-between-mb6">
          <label htmlFor="impact-custom-files" className="qpv-field-label">
            Or Enter Custom Changed Files (one per line):
          </label>
          <button
            type="button"
            className="btn btn-secondary qpv-btn-xxs"
            onClick={() => void handleCalculateImpact()}
            disabled={impactLoading}
          >
            {impactLoading ? "Calculating..." : "🔍 Recalculate Custom Impact"}
          </button>
        </div>
        <textarea
          id="impact-custom-files"
          value={customDiffInput}
          onChange={(e) => {
            setCustomDiffInput(e.target.value);
            setPrDiffPreset("");
          }}
          rows={3} className="qpv-files-input"
        />
      </div>

      {/* Impact Result Card */}
      {regressionPlan && (
        <div className="qpv-impact-panel">
          <div className="qpv-row-between-mb12">
            <span className="qpv-impact-title">
              🎯 Targeted Test Impact Set ({regressionPlan.selected_test_files?.length || 0} Suites Selected)
            </span>
            <div className="qpv-wrap-row-6">
              {regressionPlan.selected_tags?.map((tag: string) => (
                <span key={tag} className="badge badge-info qpv-badge-tag">
                  tag:{tag}
                </span>
              ))}
            </div>
          </div>

          {/* Selected test files */}
          <div className="qpv-mb12">
            <span className="qpv-caption-label">
              Impacted Test Files:
            </span>
            <div className="qpv-file-chips">
              {regressionPlan.selected_test_files?.map((file: string) => (
                <code key={file} className="qpv-file-chip">
                  {file}
                </code>
              ))}
            </div>
          </div>

          {/* Generated Commands */}
          <div className="qpv-command-grid">
            <div>
              <span className="qpv-caption-label-tight">
                Generated Pytest Command:
              </span>
              <pre className="qpv-command-pytest">
                {regressionPlan.pytest_command}
              </pre>
            </div>
            <div>
              <span className="qpv-caption-label-tight">
                Generated Playwright Command:
              </span>
              <pre className={`qpv-command-playwright ${regressionPlan.playwright_command ? "qpv-text-warning" : "qpv-text-muted"}`}>
                {regressionPlan.playwright_command || "# No UI specs impacted"}
              </pre>
            </div>
          </div>

          {/* Reasoning list */}
          <div>
            <span className="qpv-caption-label">
              Impact Reasoning & Dependency Trace:
            </span>
            <ul className="qpv-reasoning-list">
              {regressionPlan.reasoning?.map((r: string, idx: number) => (
                <li key={idx}>{r}</li>
              ))}
            </ul>
          </div>
        </div>
      )}
    </div>
  );
}
