import { AsyncBoundary, EmptyState } from "../../components/DataState";
import type { QaPlatformState } from "../useQaPlatform";

/** Defect engineering sub-tab: the injectable defect catalog. */
export function QaDefectsTab({ qa }: { qa: QaPlatformState }) {
  const { defectsState, defectsList, retryDefects } = qa;
  return (
    <div className="card fade-in">
      <div className="card-header">
        <div>
          <h2 className="card-title">Engineered Defect Catalog (AGENTS.md Section 9)</h2>
          <p className="card-subtitle">
            Intentional, reproducible defect scenarios designed for automated QA detection without contaminating production baseline.
          </p>
        </div>
      </div>

      <AsyncBoundary
        loading={defectsState === "loading"}
        error={defectsState === "error" ? "The defect catalog could not be loaded." : null}
        empty={defectsList.length === 0}
        loadingLabel="Loading the defect catalog…"
        loadingTestId="defects-loading"
        errorTitle="Defect catalog unavailable"
        errorTestId="defects-error"
        onRetry={retryDefects}
        emptyFallback={<EmptyState testId="defects-empty">No engineered defects are registered.</EmptyState>}
      >
        <div className="defects-grid">
          {defectsList.map((defect) => (
            <div key={defect.id} className="defect-card" data-testid={`defect-card-${defect.id}`}>
              <div className="qpv-row-between">
                <span className="defect-category-badge">{defect.category}</span>
                <code className="qpv-caption-muted">
                  {defect.affected_endpoint}
                </code>
              </div>
              <h4 className="qpv-defect-name">
                {defect.name}
              </h4>
              <p className="qpv-defect-description">
                {defect.description}
              </p>
              <div>
                <div className="qpv-defect-label-trigger">
                  Trigger Header:
                </div>
                <div className="code-snippet">
                  {defect.how_to_reproduce}
                </div>
              </div>
              <div>
                <div className="qpv-defect-label-assertion">
                  QA Test Assertion:
                </div>
                <p className="qpv-defect-detection">
                  {defect.expected_qa_detection}
                </p>
              </div>
            </div>
          ))}
        </div>
      </AsyncBoundary>
    </div>
  );
}
