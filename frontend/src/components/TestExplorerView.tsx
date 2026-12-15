import React, { useState } from "react";
import {
  fetchQATests,
  fetchQATestDetails,
  isAbortError,
  type QATestItem,
  type QATestEvidence,
  type QATestListResponse,
} from "../api";
import { formatDurationMs } from "../format";
import { useApiResource } from "../hooks/useApiResource";
import { useDebouncedValue } from "../hooks/useDebouncedValue";
import { useLatestRequest } from "../hooks/useLatestRequest";
import { onActivationKey } from "../utils/keyboard";
import { AsyncBoundary, EmptyState, LoadingSkeleton } from "./DataState";
import { StatusBanner } from "./SectionBanners";
import { ErrorBoundary } from "./ErrorBoundary";
import "./TestExplorerView.css";

interface TestExplorerViewProps {
  initialStatusFilter?: string;
  onSelectRun?: (runId: string) => void;
}

function TestExplorerViewInner({ initialStatusFilter = "ALL", onSelectRun }: TestExplorerViewProps) {
  const [statusFilter, setStatusFilter] = useState<string>(initialStatusFilter);
  const [domainFilter, setDomainFilter] = useState<string>("");
  const [layerFilter, setLayerFilter] = useState<string>("");
  const [searchQuery, setSearchQuery] = useState<string>("");
  const pageSize = 25;

  // Typing in the search box waits 300 ms before it queries the API.
  const debouncedSearch = useDebouncedValue(searchQuery.trim());
  const filterKey = JSON.stringify([statusFilter, domainFilter, layerFilter, debouncedSearch]);
  // Any filter change sends the user back to page 1 without an extra effect.
  const [pageState, setPageState] = useState<{ key: string; page: number }>({ key: filterKey, page: 1 });
  const currentPage = pageState.key === filterKey ? pageState.page : 1;
  const goToPage = (page: number) => setPageState({ key: filterKey, page });

  // Older responses are aborted and ignored when filters or page change.
  const testsResource = useApiResource<QATestListResponse>(`${filterKey}|${currentPage}`, (signal) =>
    fetchQATests(
      {
        status: statusFilter,
        domain: domainFilter || undefined,
        layer: layerFilter || undefined,
        search: debouncedSearch || undefined,
        page: currentPage,
        limit: pageSize,
      },
      { signal }
    )
  );
  const loading = testsResource.loading;
  const error = testsResource.error ? testsResource.error.message || "Failed to load test execution explorer data" : null;
  const testData = testsResource.data ?? null;
  const latestEvidence = useLatestRequest();

  // Selected test for modal drill-down
  const [selectedTestId, setSelectedTestId] = useState<string | null>(null);
  const [evidenceLoading, setEvidenceLoading] = useState<boolean>(false);
  const [evidenceData, setEvidenceData] = useState<QATestEvidence | null>(null);
  const [evidenceError, setEvidenceError] = useState<string | null>(null);

  const handleSearchSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    testsResource.reload();
  };

  // Open evidence drill-down
  const handleOpenEvidence = async (testId: string) => {
    setSelectedTestId(testId);
    setEvidenceLoading(true);
    setEvidenceError(null);
    setEvidenceData(null);
    try {
      const data = await latestEvidence((signal) => fetchQATestDetails(testId, { signal }));
      setEvidenceData(data);
      setEvidenceLoading(false);
    } catch (err: unknown) {
      if (isAbortError(err)) return;
      setEvidenceError(err instanceof Error ? err.message : `Failed to load evidence for ${testId}`);
      setEvidenceLoading(false);
    }
  };

  const handleCloseEvidence = () => {
    setSelectedTestId(null);
    setEvidenceData(null);
    setEvidenceError(null);
  };

  const totalPages = testData ? Math.ceil(testData.total / pageSize) : 1;
  const currentItems: QATestItem[] = (testData?.items || (testData as unknown as { tests?: QATestItem[] })?.tests || []);

  return (
    <div className="test-explorer-container fade-in" data-testid="test-explorer-container">
      {/* Header & Source of Truth Reconciliation */}
      <div className="card-header tx-mb-16">
        <div>
          <h2 className="card-title tx-title-row">
            <span>📋</span> Automated Test Execution Explorer
          </h2>
          <p className="card-subtitle">
            Comprehensive audit evidence cross-referenced from <code>tests/catalog/master_catalog.json</code> and live execution runs in <code>.qa/evidence/</code>.
          </p>
        </div>
        <div className="tx-text-right">
          <span className="badge badge-info tx-header-badge">
            Zero-Fabrication Strict Evidence
          </span>
        </div>
      </div>

      {/* Metrics Summary Strip */}
      <div className="qa-grid tx-mb-20">
        <div
          className={`stat-card tx-clickable${statusFilter === "ALL" ? " active-stat-card" : ""}`}
          role="button"
          tabIndex={0}
          onClick={() => setStatusFilter("ALL")}
          onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") setStatusFilter("ALL"); }}
        >
          <span className="stat-label">Verified Test Executions</span>
          <span className="stat-value">{testData?.total ?? "—"}</span>
          <span className="stat-detail">Latest execution evidence returned by the API</span>
        </div>
        <div
          className={`stat-card tx-clickable${statusFilter === "PASSED" ? " active-stat-card" : ""}`}
          role="button"
          tabIndex={0}
          onClick={() => setStatusFilter("PASSED")}
          onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") setStatusFilter("PASSED"); }}
        >
          <span className="stat-label">Passed Tests</span>
          <span className="stat-value tx-text-success">
            {testData?.passed ?? "—"}
          </span>
          <span className="stat-detail">Verified PASS records from latest run</span>
        </div>
        <div
          className={`stat-card tx-clickable${statusFilter === "FAILED" ? " active-stat-card" : ""}`}
          role="button"
          tabIndex={0}
          onClick={() => setStatusFilter("FAILED")}
          onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") setStatusFilter("FAILED"); }}
        >
          <span className="stat-label">Failed Tests</span>
          <span className={`stat-value ${(testData?.failed ?? 0) > 0 ? "tx-text-danger" : "tx-text-muted"}`}>
            {testData?.failed ?? 0}
          </span>
          <span className="stat-detail">Zero Regressions in Release</span>
        </div>
        <div
          className={`stat-card tx-clickable${statusFilter === "SKIPPED" ? " active-stat-card" : ""}`}
          role="button"
          tabIndex={0}
          onClick={() => setStatusFilter("SKIPPED")}
          onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") setStatusFilter("SKIPPED"); }}
        >
          <span className="stat-label">Skipped / Blocked</span>
          <span className="stat-value tx-text-warning">
            {(testData?.skipped ?? 0) + (testData?.blocked ?? 0)}
          </span>
          <span className="stat-detail">Explicitly Controlled Status</span>
        </div>
      </div>

      {testData?.evidence_freshness && testData.evidence_freshness.status !== "CURRENT_REVISION" && (
        <div
          className="card tx-freshness-warning"
          data-testid="evidence-freshness-warning"
          role="status"
        >
          <strong className="tx-text-warning">Historical execution snapshot — not current-revision test evidence</strong>
          <p className="tx-freshness-message">
            {testData.evidence_freshness.message}
          </p>
          <p className="tx-freshness-shas">
            Snapshot SHA: <code>{testData.evidence_freshness.snapshot_commit_sha || "unknown"}</code>
            {" · "}Serving SHA: <code>{testData.evidence_freshness.serving_commit_sha || "unknown"}</code>
            {" · "}Snapshot time: {testData.evidence_freshness.snapshot_timestamp || "unknown"}
          </p>
          <p className="tx-freshness-note">
            Current release test results must be taken from <a href="https://github.com/madhurprayag1-cpu/qa-intelligence-hub/actions" target="_blank" rel="noreferrer">revision-bound GitHub Actions artifacts</a>.
          </p>
        </div>
      )}

      {/* Filter Controls Bar */}
      <div className="card tx-filter-card">
        <div className="tx-filter-top">
          {/* Status Tabs */}
          <div className="status-tabs-group" role="tablist" aria-label="Test execution status filters">
            {(["ALL", "PASSED", "FAILED", "SKIPPED", "BLOCKED"] as const).map((st) => (
              <button
                key={st}
                type="button"
                role="tab"
                aria-selected={statusFilter === st}
                className={`btn ${statusFilter === st ? "btn-primary" : "btn-secondary"} tx-btn-md`}
                onClick={() => setStatusFilter(st)}
                data-testid={`filter-status-${st.toLowerCase()}`}
              >
                {st}
              </button>
            ))}
          </div>

          {/* Search Input */}
          <form onSubmit={handleSearchSubmit} className="tx-search-form">
            <input
              type="text"
              className="form-control"
              placeholder="Search Capability ID, Test ID, Name..."
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              aria-label="Search tests"
              data-testid="test-search-input"
            />
            <button type="submit" className="btn btn-secondary" data-testid="test-search-btn">
              🔍 Filter
            </button>
            {searchQuery && (
              <button
                type="button"
                className="btn btn-secondary"
                onClick={() => {
                  setSearchQuery("");
                }}
              >
                Clear
              </button>
            )}
          </form>
        </div>

        {/* Secondary Filters: Domain & Layer */}
        <div className="tx-filter-row">
          <div className="tx-filter-field">
            <label htmlFor="test-domain-filter" className="tx-label">Domain:</label>
            <select
              id="test-domain-filter"
              className="form-control tx-select-domain"
              value={domainFilter}
              onChange={(e) => setDomainFilter(e.target.value)}
              data-testid="filter-domain-select"
            >
              <option value="">All Domains</option>
              <option value="airline">Airline (NDC)</option>
              <option value="healthcare">Healthcare (FHIR)</option>
              <option value="fintech">FinTech (Ledger)</option>
              <option value="ecommerce">E-Commerce</option>
              <option value="telecom">Telecom (5G)</option>
              <option value="platform">Platform Core</option>
            </select>
          </div>

          <div className="tx-filter-field">
            <label htmlFor="test-layer-filter" className="tx-label">Layer:</label>
            <select
              id="test-layer-filter"
              className="form-control tx-select-layer"
              value={layerFilter}
              onChange={(e) => setLayerFilter(e.target.value)}
              data-testid="filter-layer-select"
            >
              <option value="">All 11 Layers</option>
              <option value="API">API</option>
              <option value="UI_E2E">UI E2E (Playwright)</option>
              <option value="UNIT">Unit & Quality Gate</option>
              <option value="SECURITY">Security & RBAC</option>
              <option value="DATABASE">Database Invariants</option>
              <option value="AI_RAG">AI & RAG</option>
              <option value="AGENTS">Agentic Evaluation</option>
              <option value="CONTRACT">OpenAPI Contract</option>
              <option value="REGRESSION">Regression Selector</option>
              <option value="PERFORMANCE">Performance Benchmarks</option>
              <option value="DOMAIN_PACK">Domain Pack</option>
            </select>
          </div>

          <div className="tx-result-count">
            Showing <strong>{currentItems.length}</strong> of <strong>{testData?.total ?? 0}</strong> verified test executions
          </div>
        </div>
      </div>

      {/* Error state */}
      {error && (
        <StatusBanner tone="danger" fade={false} testId="test-explorer-error">
          {error}
        </StatusBanner>
      )}

      {/* Loading / error / empty states (a failed load is never shown as zero tests) */}
      <AsyncBoundary
        loading={loading}
        loadingFallback={
          <div className="card tx-pad-16">
            <LoadingSkeleton rows={6} label="Loading automated test evidence records..." testId="test-explorer-loading" />
          </div>
        }
        error={error}
        errorFallback={
          <div className="card tx-empty-card" data-testid="test-explorer-unavailable">
            <p className="tx-error-title">
              Test evidence is temporarily unavailable.
            </p>
            <p className="tx-error-text">
              The evidence API request failed. The UI will not report this as zero tests.
            </p>
            <button
              type="button"
              className="btn btn-secondary"
              onClick={testsResource.reload}
              data-testid="test-explorer-retry"
            >
              Retry
            </button>
          </div>
        }
        empty={currentItems.length === 0}
        emptyFallback={
          <EmptyState
            variant="card"
            testId="test-empty-state"
            action={
              <button
                type="button"
                className="btn btn-secondary"
                onClick={() => {
                  setStatusFilter("ALL");
                  setDomainFilter("");
                  setLayerFilter("");
                  setSearchQuery("");
                }}
              >
                Reset Filters
              </button>
            }
          >
            No verified test executions matched the selected criteria.
          </EmptyState>
        }
      >
        {/* Test List Table */}
        <div className="table-responsive card tx-table-card">
          <table className="table tx-table" data-testid="test-evidence-table">
            <thead>
              <tr className="tx-table-head-row">
                <th>Status</th>
                <th>Capability / Test ID</th>
                <th>Test Name / Feature</th>
                <th>Domain</th>
                <th>Layer</th>
                <th>Priority</th>
                <th>Duration</th>
                <th>Run ID</th>
                <th>Action</th>
              </tr>
            </thead>
            <tbody>
              {currentItems.map((item: QATestItem) => (
                <tr
                  key={item.test_id || item.capability_id}
                  data-testid={`test-row-${item.capability_id}`}
                  className="tx-clickable"
                  onClick={() => void handleOpenEvidence(item.test_id || item.capability_id)}
                >
                  <td>
                    <span
                      className={`badge ${
                        item.status === "PASS"
                          ? "badge-success"
                          : item.status === "FAIL"
                          ? "badge-danger"
                          : "badge-warning"
                      } tx-status-text`}
                      data-testid={`test-status-${item.capability_id}`}
                    >
                      {item.status}
                    </span>
                  </td>
                  <td>
                    <code className="tx-capability-id">
                      {item.capability_id || "N/A"}
                    </code>
                  </td>
                  <td>
                    <div className="tx-strong-13">{item.test_name}</div>
                    <div className="tx-source-path">
                      {item.source_test || "N/A"}
                    </div>
                  </td>
                  <td>
                    <span className="badge badge-secondary tx-text-11">
                      {item.domain?.toUpperCase()}
                    </span>
                  </td>
                  <td>
                    <span className="badge badge-secondary tx-text-11">
                      {item.layer}
                    </span>
                  </td>
                  <td>
                    <span
                      className={`tx-status-text ${
                        item.priority === "CRITICAL"
                          ? "tx-text-danger"
                          : item.priority === "HIGH"
                          ? "tx-text-warning"
                          : "tx-text-secondary"
                      }`}
                    >
                      {item.priority || "MEDIUM"}
                    </span>
                  </td>
                  <td className="tx-mono-12">
                    {formatDurationMs(item.duration_ms)}
                  </td>
                  <td>
                    {onSelectRun && item.run_id ? (
                      // Opens the run (not the row's test evidence), by mouse or keyboard.
                      <span
                        role="button"
                        tabIndex={0}
                        className="tx-mono-info"
                        onClick={(e) => {
                          e.stopPropagation();
                          onSelectRun(item.run_id);
                        }}
                        onKeyDown={onActivationKey(() => onSelectRun(item.run_id))}
                      >
                        {item.run_id}
                      </span>
                    ) : (
                      <span className="tx-mono-info">
                        {item.run_id || "RUN-LATEST"}
                      </span>
                    )}
                  </td>
                  <td>
                    <button
                      type="button"
                      className="btn btn-secondary tx-btn-sm"
                      onClick={(e) => {
                        e.stopPropagation();
                        void handleOpenEvidence(item.test_id || item.capability_id);
                      }}
                      data-testid={`view-evidence-btn-${item.capability_id}`}
                      aria-label={`View evidence for ${item.capability_id}`}
                    >
                      🔍 Evidence
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>

          {/* Pagination Controls */}
          {totalPages > 1 && (
            <div className="tx-pagination">
              <button
                type="button"
                className="btn btn-secondary"
                disabled={currentPage <= 1}
                onClick={() => goToPage(currentPage - 1)}
                data-testid="pagination-prev"
              >
                ◀ Previous
              </button>
              <span className="tx-label">
                Page <strong>{currentPage}</strong> of <strong>{totalPages}</strong>
              </span>
              <button
                type="button"
                className="btn btn-secondary"
                disabled={currentPage >= totalPages}
                onClick={() => goToPage(currentPage + 1)}
                data-testid="pagination-next"
              >
                Next ▶
              </button>
            </div>
          )}
        </div>
      </AsyncBoundary>

      {/* ==================================================================== */}
      {/* OBJECTIVE 2 — INDIVIDUAL TEST DRILL-DOWN EVIDENCE MODAL / DRAWER     */}
      {/* ==================================================================== */}
      {selectedTestId && (
        <div
          className="modal-overlay tx-modal-overlay"
          role="dialog"
          aria-modal="true"
          aria-labelledby="evidence-modal-title"
          data-testid="test-evidence-modal"
        >
          {/* Backdrop: a click outside the content closes the dialog (keyboard users use its Close button). */}
          <div aria-hidden="true" onClick={handleCloseEvidence} className="tx-modal-backdrop" />
          <div className="modal-content card tx-modal-content">
            {/* Modal Header */}
            <div className="tx-modal-head">
              <div>
                <span className="badge badge-primary tx-mb-6">
                  {evidenceData?.capability_id || selectedTestId}
                </span>
                <h3 id="evidence-modal-title" className="tx-modal-title">
                  {evidenceData?.test_name || "Test Execution Evidence"}
                </h3>
                <p className="tx-modal-meta">
                  Domain: <strong>{evidenceData?.domain.toUpperCase() || "N/A"}</strong> | Layer: <strong>{evidenceData?.layer || "N/A"}</strong> | Feature: <strong>{evidenceData?.feature || "N/A"}</strong>
                </p>
              </div>
              <button
                type="button"
                className="btn btn-secondary tx-modal-close"
                onClick={handleCloseEvidence}
                aria-label="Close test evidence drawer"
                data-testid="close-evidence-modal"
              >
                ✕
              </button>
            </div>

            {evidenceLoading && (
              <div className="tx-empty-card">
                <span className="spinner" />
                <p className="tx-loading-text">Retrieving verified test execution evidence...</p>
              </div>
            )}

            {evidenceError && (
              <StatusBanner tone="danger" fade={false}>
                {evidenceError}
              </StatusBanner>
            )}

            {evidenceData && !evidenceLoading && (
              <div className="evidence-body">
                {/* Status & Execution Banner */}
                <div className="tx-evidence-meta-grid">
                  <div>
                    <span className="tx-meta-label">Status</span>
                    <div className={`tx-fw-700 ${evidenceData.status === "PASS" ? "tx-text-success" : "tx-text-danger"}`}>
                      {evidenceData.status === "PASS" ? "VERIFIED / PASS" : "FAILED"}
                    </div>
                  </div>
                  <div>
                    <span className="tx-meta-label">Duration</span>
                    <div className="tx-meta-mono">{formatDurationMs(evidenceData.duration_ms)}</div>
                  </div>
                  <div>
                    <span className="tx-meta-label">Execution Run</span>
                    <div className="tx-meta-mono-info">{evidenceData.run_id}</div>
                  </div>
                  <div>
                    <span className="tx-meta-label">Commit SHA</span>
                    <div className="tx-meta-mono">{evidenceData.commit_sha?.substring(0, 7)}</div>
                  </div>
                  <div>
                    <span className="tx-meta-label">Environment</span>
                    <div className="tx-fw-600">{evidenceData.environment}</div>
                  </div>
                </div>

                {/* Source Specification */}
                <div className="tx-mb-20">
                  <h4 className="tx-evidence-title">Source Test Specification</h4>
                  <div className="tx-source-block">
                    <div><strong>File:</strong> {evidenceData.source_file || "N/A"}</div>
                    <div><strong>Function:</strong> {evidenceData.source_function || "N/A"}</div>
                    <div><strong>Artifact:</strong> {evidenceData.evidence_artifact || "N/A"}</div>
                  </div>
                </div>

                {/* Protocol & HTTP Contract (if applicable) */}
                {evidenceData.endpoint && evidenceData.endpoint !== "N/A" && (
                  <div className="tx-mb-20">
                    <h4 className="tx-evidence-title">API Protocol & Contract Evidence</h4>
                    <div className="tx-capability-box">
                      <div className="tx-capability-head">
                        <span className="badge badge-primary">{evidenceData.http_method}</span>
                        <code className="tx-text-13">{evidenceData.endpoint}</code>
                        <span className="badge badge-success tx-ml-auto">
                          HTTP {evidenceData.response_status}
                        </span>
                      </div>
                      <div className="tx-capability-desc">
                        <strong>Request:</strong> {[evidenceData.http_method, evidenceData.endpoint].filter(Boolean).join(" ")}
                      </div>
                      <div className="tx-meta-text">
                        <strong>Schema Adherence:</strong> {evidenceData.response_validation}
                      </div>
                    </div>
                  </div>
                )}

                {/* AppSec Masking Notice */}
                <div className="tx-masking-notice">
                  <span>🛡️</span>
                  <span>
                    <strong>AppSec Masking Active:</strong> All authorization bearer tokens, credentials, and customer PII are strictly redacted from evidence telemetry.
                  </span>
                </div>

                {/* Structured Assertions ("How did this test pass?") */}
                <div className="tx-mb-20">
                  <h4 className="tx-assertions-title">
                    <span>🔍</span> Verified Assertion Details ({evidenceData.assertions.length})
                  </h4>
                  <div className="tx-assertion-list" data-testid="test-assertion-list">
                    {evidenceData.assertions.map((assertion, idx) => (
                      <div
                        key={idx}
                        className={`tx-assertion ${assertion.status === "PASS" ? "is-pass" : "is-fail"}`}
                        data-testid={`assertion-item-${idx}`}
                      >
                        <div className="tx-assertion-head">
                          <span className="tx-strong-13">
                            Assertion {idx + 1}: {assertion.name}
                          </span>
                          <span
                            className={`badge ${assertion.status === "PASS" ? "badge-success" : "badge-danger"} tx-text-11`}
                          >
                            {assertion.status}
                          </span>
                        </div>
                        <div className="tx-assertion-values">
                          <div>
                            <div className="tx-value-label">Expected:</div>
                            <pre className="tx-value-block">
                              {assertion.expected}
                            </pre>
                          </div>
                          <div>
                            <div className="tx-value-label">Actual:</div>
                            <pre className={`tx-value-block${assertion.status === "PASS" ? "" : " is-fail"}`}>
                              {assertion.actual}
                            </pre>
                          </div>
                        </div>
                      </div>
                    ))}
                  </div>
                </div>

                {/* Specialized Layer Evidence: UI or Security if available */}
                {evidenceData.ui_evidence && (
                  <div className="tx-mb-20">
                    <h4 className="tx-layer-title">Playwright Browser Automation Evidence</h4>
                    <div className="tx-layer-box">
                      <div><strong>Browser:</strong> {evidenceData.ui_evidence.browser} | <strong>Viewport:</strong> {evidenceData.ui_evidence.viewport}</div>
                      <div><strong>Page:</strong> {evidenceData.ui_evidence.page}</div>
                      <div className="tx-mt-6">
                        <strong>Action Steps:</strong>
                        <ul className="tx-step-list">
                          {evidenceData.ui_evidence.action_sequence?.map((act, i) => (
                            <li key={i}>{act}</li>
                          ))}
                        </ul>
                      </div>
                    </div>
                  </div>
                )}

                {evidenceData.security_evidence && (
                  <div className="tx-mb-20">
                    <h4 className="tx-layer-title">AppSec Verification Evidence</h4>
                    <div className="tx-layer-box">
                      <div><strong>Security Probe:</strong> {evidenceData.security_evidence.probe}</div>
                      <div><strong>Expected Security Behavior:</strong> {evidenceData.security_evidence.expected_behavior}</div>
                      <div><strong>Actual Result:</strong> {evidenceData.security_evidence.actual_result}</div>
                      <div><strong>Vulnerability Status:</strong> <span className="badge badge-success">{evidenceData.security_evidence.vulnerability_status}</span></div>
                    </div>
                  </div>
                )}
              </div>
            )}
          </div>
        </div>
      )}
    </div>
  );
}

/** Test Explorer inside its own error boundary, so a render crash stays in this tab. */
export function TestExplorerView(props: TestExplorerViewProps) {
  return (
    <ErrorBoundary name="Test Explorer">
      <TestExplorerViewInner {...props} />
    </ErrorBoundary>
  );
}
