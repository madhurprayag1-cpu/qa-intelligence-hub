import React, { useState } from "react";
import { fetchQATests, type QATestItem, type QATestListResponse } from "../api";
import { formatDateTime, formatDurationMs, MISSING_VALUE } from "../format";
import { useApiResource } from "../hooks/useApiResource";
import { useDebouncedValue } from "../hooks/useDebouncedValue";
import { onActivationKey } from "../utils/keyboard";
import { AsyncBoundary, EmptyState, LoadingSkeleton } from "./DataState";
import { StatusBanner } from "./SectionBanners";
import { ErrorBoundary } from "./ErrorBoundary";
import { EvidenceDialog } from "./EvidenceDialog";
import { TestTrendArrow } from "./TestTrendArrow";
import { ciRunUrl, NOT_RECORDED, orNotRecorded, shortSha } from "./evidenceFormat";
import { ProofCoveragePanel, StoredProofBadge } from "./ProofCoveragePanel";
import "./TestExplorerView.css";

interface TestExplorerViewProps {
  onSelectRun?: (runId: string) => void;
}

function TestExplorerViewInner({ onSelectRun }: TestExplorerViewProps) {
  const [statusFilter, setStatusFilter] = useState<string>("ALL");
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
  // A count is shown only when the API answered; an outage never reads as zero.
  const countText = (value: number | undefined) => (error ? "unavailable" : (value ?? MISSING_VALUE));
  const statValueClass = error ? "stat-value tx-stat-unavailable" : "stat-value";
  const skippedOrBlocked = testData ? (testData.skipped ?? 0) + (testData.blocked ?? 0) : undefined;
  const storedRun = testData?.evidence_freshness;
  const runUrl = ciRunUrl(testData?.run_id);

  // Test whose evidence dialog is open, and the button that gets the focus back when it closes.
  const [openEvidence, setOpenEvidence] = useState<{ testId: string; runId?: string; opener: HTMLElement | null; tab?: "history" } | null>(null);

  const handleSearchSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    testsResource.reload();
  };

  const handleCloseEvidence = () => {
    openEvidence?.opener?.focus();
    setOpenEvidence(null);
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
            Test results stored from a CI run in <code>.qa/evidence/</code>. Opening this page runs no test. Priorities
            come from <code>tests/catalog/master_catalog.json</code>.
          </p>
          <p className="tx-run-line" data-testid="test-explorer-run">
            Stored run:{" "}
            {error ? (
              "unavailable"
            ) : testData ? (
              <>
                <code>{orNotRecorded(testData.run_id)}</code>
                {" · "}commit <code>{shortSha(storedRun?.snapshot_commit_sha)}</code>
                {" · "}
                {storedRun?.snapshot_timestamp ? formatDateTime(storedRun.snapshot_timestamp) : "date not recorded"}
                {runUrl && (
                  <>
                    {" · "}
                    <a href={runUrl} target="_blank" rel="noopener noreferrer">
                      Open the CI run on GitHub
                    </a>
                  </>
                )}
              </>
            ) : (
              "loading…"
            )}
          </p>
        </div>
      </div>

      {/* Metrics Summary Strip */}
      <div className="qa-grid tx-mb-20">
        <div
          className={`stat-card tx-clickable${statusFilter === "ALL" ? " active-stat-card" : ""}`}
          role="button"
          tabIndex={0}
          onClick={() => setStatusFilter("ALL")}
          onKeyDown={onActivationKey(() => setStatusFilter("ALL"))}
        >
          <span className="stat-label">Stored Test Results</span>
          <span className={statValueClass}>{countText(testData?.total)}</span>
          <span className="stat-detail">Records that match the filters</span>
        </div>
        <div
          className={`stat-card tx-clickable${statusFilter === "PASSED" ? " active-stat-card" : ""}`}
          role="button"
          tabIndex={0}
          onClick={() => setStatusFilter("PASSED")}
          onKeyDown={onActivationKey(() => setStatusFilter("PASSED"))}
        >
          <span className="stat-label">Passed Tests</span>
          <span className={`${statValueClass} tx-text-warning`}>{countText(testData?.passed)}</span>
          <span className="stat-detail">Stored PASS outcomes; not semantic proof</span>
        </div>
        <div
          className={`stat-card tx-clickable${statusFilter === "FAILED" ? " active-stat-card" : ""}`}
          role="button"
          tabIndex={0}
          onClick={() => setStatusFilter("FAILED")}
          onKeyDown={onActivationKey(() => setStatusFilter("FAILED"))}
        >
          <span className="stat-label">Failed Tests</span>
          <span className={`${statValueClass} ${(testData?.failed ?? 0) > 0 ? "tx-text-danger" : "tx-text-muted"}`}>
            {countText(testData?.failed)}
          </span>
          <span className="stat-detail">FAIL records that match the filters</span>
        </div>
        <div
          className={`stat-card tx-clickable${statusFilter === "SKIPPED" ? " active-stat-card" : ""}`}
          role="button"
          tabIndex={0}
          onClick={() => setStatusFilter("SKIPPED")}
          onKeyDown={onActivationKey(() => setStatusFilter("SKIPPED"))}
        >
          <span className="stat-label">Skipped / Blocked</span>
          <span className={`${statValueClass} tx-text-warning`}>{countText(skippedOrBlocked)}</span>
          <span className="stat-detail">SKIP or BLOCKED records that match the filters</span>
        </div>
      </div>

      {testData && <ProofCoveragePanel coverage={testData.proof_coverage} />}

      {testData?.evidence_freshness && testData.evidence_freshness.status !== "CURRENT_REVISION" && (
        <div
          className="card tx-freshness-warning"
          data-testid="evidence-freshness-warning"
          role="status"
        >
          <strong className="tx-text-warning">
            {testData.evidence_freshness.status === "HISTORICAL_REVISION"
              ? "These results are from another revision than the one this API serves"
              : "Not known if these results are from the revision this API serves"}
          </strong>
          <p className="tx-freshness-message">
            {testData.evidence_freshness.message}
          </p>
          <p className="tx-freshness-shas">
            Snapshot SHA: <code>{testData.evidence_freshness.snapshot_commit_sha || "unknown"}</code>
            {" · "}Serving SHA: <code>{testData.evidence_freshness.serving_commit_sha || "unknown"}</code>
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
              <option value="airline">Airline (NDC-inspired)</option>
              <option value="healthcare">Healthcare (FHIR-inspired)</option>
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
              <option value="">All Layers</option>
              <option value="API">API</option>
              <option value="UI_E2E">UI E2E (Playwright)</option>
              <option value="UNIT">Unit & Quality Gate</option>
              <option value="SECURITY">Security & RBAC</option>
              <option value="DATABASE">Database Invariants</option>
              <option value="AI_RAG">AI & RAG</option>
              <option value="AGENTS">Assistant checks</option>
              <option value="CONTRACT">OpenAPI Contract</option>
              <option value="REGRESSION">Regression Selector</option>
              <option value="PERFORMANCE">Performance Benchmarks</option>
              <option value="DOMAIN_PACK">Domain Pack</option>
            </select>
          </div>

          {testData && (
            <div className="tx-result-count">
              Showing <strong>{currentItems.length}</strong> of <strong>{testData.total}</strong> stored results
            </div>
          )}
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
            <LoadingSkeleton rows={6} label="Loading stored test results…" testId="test-explorer-loading" />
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
            No stored test result matches the filters.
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
                  onClick={(e) =>
                    setOpenEvidence({
                      testId: item.test_id || item.capability_id,
                      runId: item.run_id || testData?.run_id || undefined,
                      opener: e.currentTarget.querySelector<HTMLElement>("[data-evidence-button]"),
                    })
                  }
                >
                  <td>
                    <TestTrendArrow
                      trend={item.trend}
                      testId={item.capability_id}
                      onOpen={(opener) =>
                        setOpenEvidence({ testId: item.test_id || item.capability_id, runId: item.run_id || testData?.run_id || undefined, opener, tab: "history" })
                      }
                    />{" "}
                    <StoredProofBadge
                      status={item.status}
                      semanticStatus={item.proof?.semantic_status}
                      evidenceGap={item.proof?.evidence_gap}
                      className="tx-status-text"
                      testId={`test-status-${item.capability_id}`}
                    />
                  </td>
                  <td>
                    <code className="tx-capability-id">
                      {orNotRecorded(item.capability_id)}
                    </code>
                  </td>
                  <td>
                    <div className="tx-strong-13">{item.test_name}</div>
                    <div className="tx-source-path">
                      {orNotRecorded(item.source_test)}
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
                      {orNotRecorded(item.priority)}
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
                        {item.run_id || NOT_RECORDED}
                      </span>
                    )}
                  </td>
                  <td>
                    <button
                      type="button"
                      className="btn btn-secondary tx-btn-sm"
                      data-evidence-button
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

      {openEvidence && <EvidenceDialog testId={openEvidence.testId} runId={openEvidence.runId} initialTab={openEvidence.tab} onClose={handleCloseEvidence} />}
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
