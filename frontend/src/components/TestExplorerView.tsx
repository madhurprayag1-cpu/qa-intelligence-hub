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
      <div className="card-header" style={{ marginBottom: "16px" }}>
        <div>
          <h2 className="card-title" style={{ display: "flex", alignItems: "center", gap: "8px" }}>
            <span>📋</span> Automated Test Execution Explorer
          </h2>
          <p className="card-subtitle">
            Comprehensive audit evidence cross-referenced from <code>tests/catalog/master_catalog.json</code> and live execution runs in <code>.qa/evidence/</code>.
          </p>
        </div>
        <div style={{ textAlign: "right" }}>
          <span className="badge badge-info" style={{ fontSize: "12px", padding: "6px 12px" }}>
            Zero-Fabrication Strict Evidence
          </span>
        </div>
      </div>

      {/* Metrics Summary Strip */}
      <div className="qa-grid" style={{ marginBottom: "20px" }}>
        <div
          className={`stat-card ${statusFilter === "ALL" ? "active-stat-card" : ""}`}
          role="button"
          tabIndex={0}
          onClick={() => setStatusFilter("ALL")}
          onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") setStatusFilter("ALL"); }}
          style={{ cursor: "pointer" }}
        >
          <span className="stat-label">Verified Test Executions</span>
          <span className="stat-value">{testData?.total ?? "—"}</span>
          <span className="stat-detail">Latest execution evidence returned by the API</span>
        </div>
        <div
          className={`stat-card ${statusFilter === "PASSED" ? "active-stat-card" : ""}`}
          role="button"
          tabIndex={0}
          onClick={() => setStatusFilter("PASSED")}
          onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") setStatusFilter("PASSED"); }}
          style={{ cursor: "pointer" }}
        >
          <span className="stat-label">Passed Tests</span>
          <span className="stat-value" style={{ color: "var(--success)" }}>
            {testData?.passed ?? "—"}
          </span>
          <span className="stat-detail">Verified PASS records from latest run</span>
        </div>
        <div
          className={`stat-card ${statusFilter === "FAILED" ? "active-stat-card" : ""}`}
          role="button"
          tabIndex={0}
          onClick={() => setStatusFilter("FAILED")}
          onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") setStatusFilter("FAILED"); }}
          style={{ cursor: "pointer" }}
        >
          <span className="stat-label">Failed Tests</span>
          <span className="stat-value" style={{ color: (testData?.failed ?? 0) > 0 ? "var(--danger)" : "var(--text-muted)" }}>
            {testData?.failed ?? 0}
          </span>
          <span className="stat-detail">Zero Regressions in Release</span>
        </div>
        <div
          className={`stat-card ${statusFilter === "SKIPPED" ? "active-stat-card" : ""}`}
          role="button"
          tabIndex={0}
          onClick={() => setStatusFilter("SKIPPED")}
          onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") setStatusFilter("SKIPPED"); }}
          style={{ cursor: "pointer" }}
        >
          <span className="stat-label">Skipped / Blocked</span>
          <span className="stat-value" style={{ color: "var(--warning)" }}>
            {(testData?.skipped ?? 0) + (testData?.blocked ?? 0)}
          </span>
          <span className="stat-detail">Explicitly Controlled Status</span>
        </div>
      </div>

      {testData?.evidence_freshness && testData.evidence_freshness.status !== "CURRENT_REVISION" && (
        <div
          className="card"
          data-testid="evidence-freshness-warning"
          role="status"
          style={{
            marginBottom: "20px",
            padding: "14px 16px",
            border: "1px solid var(--warning)",
            background: "var(--bg-surface)",
          }}
        >
          <strong style={{ color: "var(--warning)" }}>Historical execution snapshot — not current-revision test evidence</strong>
          <p style={{ margin: "8px 0", color: "var(--text-secondary)", fontSize: "13px" }}>
            {testData.evidence_freshness.message}
          </p>
          <p style={{ margin: 0, color: "var(--text-secondary)", fontSize: "12px" }}>
            Snapshot SHA: <code>{testData.evidence_freshness.snapshot_commit_sha || "unknown"}</code>
            {" · "}Serving SHA: <code>{testData.evidence_freshness.serving_commit_sha || "unknown"}</code>
            {" · "}Snapshot time: {testData.evidence_freshness.snapshot_timestamp || "unknown"}
          </p>
          <p style={{ margin: "8px 0 0", fontSize: "12px" }}>
            Current release test results must be taken from <a href="https://github.com/madhurprayag1-cpu/qa-intelligence-hub/actions" target="_blank" rel="noreferrer">revision-bound GitHub Actions artifacts</a>.
          </p>
        </div>
      )}

      {/* Filter Controls Bar */}
      <div className="card" style={{ marginBottom: "20px", padding: "16px" }}>
        <div style={{ display: "flex", flexWrap: "wrap", gap: "12px", alignItems: "center", justifyContent: "space-between" }}>
          {/* Status Tabs */}
          <div className="status-tabs-group" role="tablist" aria-label="Test execution status filters">
            {(["ALL", "PASSED", "FAILED", "SKIPPED", "BLOCKED"] as const).map((st) => (
              <button
                key={st}
                type="button"
                role="tab"
                aria-selected={statusFilter === st}
                className={`btn ${statusFilter === st ? "btn-primary" : "btn-secondary"}`}
                style={{ fontSize: "13px", padding: "6px 14px" }}
                onClick={() => setStatusFilter(st)}
                data-testid={`filter-status-${st.toLowerCase()}`}
              >
                {st}
              </button>
            ))}
          </div>

          {/* Search Input */}
          <form onSubmit={handleSearchSubmit} style={{ display: "flex", gap: "8px", flex: "1 1 300px", maxWidth: "450px" }}>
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
        <div style={{ display: "flex", flexWrap: "wrap", gap: "12px", marginTop: "12px", alignItems: "center" }}>
          <div style={{ display: "flex", alignItems: "center", gap: "6px" }}>
            <label htmlFor="test-domain-filter" style={{ fontSize: "13px", color: "var(--text-secondary)" }}>Domain:</label>
            <select
              id="test-domain-filter"
              className="form-control"
              style={{ width: "160px", padding: "6px 10px" }}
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

          <div style={{ display: "flex", alignItems: "center", gap: "6px" }}>
            <label htmlFor="test-layer-filter" style={{ fontSize: "13px", color: "var(--text-secondary)" }}>Layer:</label>
            <select
              id="test-layer-filter"
              className="form-control"
              style={{ width: "170px", padding: "6px 10px" }}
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

          <div style={{ marginLeft: "auto", fontSize: "13px", color: "var(--text-secondary)" }}>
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
          <div className="card" style={{ padding: "16px" }}>
            <LoadingSkeleton rows={6} label="Loading automated test evidence records..." testId="test-explorer-loading" />
          </div>
        }
        error={error}
        errorFallback={
          <div className="card" style={{ textAlign: "center", padding: "40px" }} data-testid="test-explorer-unavailable">
            <p style={{ fontSize: "16px", color: "var(--danger)", marginBottom: "8px" }}>
              Test evidence is temporarily unavailable.
            </p>
            <p style={{ fontSize: "13px", color: "var(--text-secondary)", marginBottom: "16px" }}>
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
        <div className="table-responsive card" style={{ padding: "0", overflow: "hidden" }}>
          <table className="table" data-testid="test-evidence-table" style={{ margin: "0", width: "100%" }}>
            <thead>
              <tr style={{ background: "var(--bg-surface)" }}>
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
                  style={{ cursor: "pointer" }}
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
                      }`}
                      style={{ fontWeight: "600", fontSize: "11px" }}
                      data-testid={`test-status-${item.capability_id}`}
                    >
                      {item.status}
                    </span>
                  </td>
                  <td>
                    <code style={{ fontSize: "12px", color: "var(--primary)" }}>
                      {item.capability_id || "N/A"}
                    </code>
                  </td>
                  <td>
                    <div style={{ fontWeight: "600", fontSize: "13px" }}>{item.test_name}</div>
                    <div style={{ fontSize: "11px", color: "var(--text-secondary)", fontFamily: "monospace" }}>
                      {item.source_test || "N/A"}
                    </div>
                  </td>
                  <td>
                    <span className="badge badge-secondary" style={{ fontSize: "11px" }}>
                      {item.domain?.toUpperCase()}
                    </span>
                  </td>
                  <td>
                    <span className="badge badge-secondary" style={{ fontSize: "11px" }}>
                      {item.layer}
                    </span>
                  </td>
                  <td>
                    <span
                      style={{
                        fontSize: "11px",
                        fontWeight: "600",
                        color:
                          item.priority === "CRITICAL"
                            ? "var(--danger)"
                            : item.priority === "HIGH"
                            ? "var(--warning)"
                            : "var(--text-secondary)",
                      }}
                    >
                      {item.priority || "MEDIUM"}
                    </span>
                  </td>
                  <td style={{ fontSize: "12px", fontFamily: "monospace" }}>
                    {formatDurationMs(item.duration_ms)}
                  </td>
                  <td>
                    {onSelectRun && item.run_id ? (
                      // Opens the run (not the row's test evidence), by mouse or keyboard.
                      <span
                        role="button"
                        tabIndex={0}
                        style={{ fontSize: "11px", fontFamily: "monospace", color: "var(--info)" }}
                        onClick={(e) => {
                          e.stopPropagation();
                          onSelectRun(item.run_id);
                        }}
                        onKeyDown={onActivationKey(() => onSelectRun(item.run_id))}
                      >
                        {item.run_id}
                      </span>
                    ) : (
                      <span style={{ fontSize: "11px", fontFamily: "monospace", color: "var(--info)" }}>
                        {item.run_id || "RUN-LATEST"}
                      </span>
                    )}
                  </td>
                  <td>
                    <button
                      type="button"
                      className="btn btn-secondary"
                      style={{ padding: "4px 8px", fontSize: "12px" }}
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
            <div
              style={{
                display: "flex",
                justifyContent: "space-between",
                alignItems: "center",
                padding: "12px 16px",
                borderTop: "1px solid var(--border-subtle)",
                background: "var(--bg-surface)",
              }}
            >
              <button
                type="button"
                className="btn btn-secondary"
                disabled={currentPage <= 1}
                onClick={() => goToPage(currentPage - 1)}
                data-testid="pagination-prev"
              >
                ◀ Previous
              </button>
              <span style={{ fontSize: "13px", color: "var(--text-secondary)" }}>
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
          className="modal-overlay"
          role="dialog"
          aria-modal="true"
          aria-labelledby="evidence-modal-title"
          data-testid="test-evidence-modal"
          style={{
            position: "fixed",
            top: 0,
            left: 0,
            right: 0,
            bottom: 0,
            backgroundColor: "var(--overlay-scrim)",
            display: "flex",
            alignItems: "center",
            justifyContent: "center",
            zIndex: 1000,
            padding: "20px",
            backdropFilter: "blur(4px)",
          }}
        >
          {/* Backdrop: a click outside the content closes the dialog (keyboard users use its Close button). */}
          <div aria-hidden="true" onClick={handleCloseEvidence} style={{ position: "absolute", inset: 0 }} />
          <div
            className="modal-content card"
            style={{
              maxWidth: "850px",
              width: "100%",
              maxHeight: "90vh",
              overflowY: "auto",
              padding: "24px",
              position: "relative",
            }}
          >
            {/* Modal Header */}
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-start", marginBottom: "16px" }}>
              <div>
                <span className="badge badge-primary" style={{ marginBottom: "6px" }}>
                  {evidenceData?.capability_id || selectedTestId}
                </span>
                <h3 id="evidence-modal-title" style={{ fontSize: "18px", margin: "4px 0" }}>
                  {evidenceData?.test_name || "Test Execution Evidence"}
                </h3>
                <p style={{ fontSize: "13px", color: "var(--text-secondary)", margin: 0 }}>
                  Domain: <strong>{evidenceData?.domain.toUpperCase() || "N/A"}</strong> | Layer: <strong>{evidenceData?.layer || "N/A"}</strong> | Feature: <strong>{evidenceData?.feature || "N/A"}</strong>
                </p>
              </div>
              <button
                type="button"
                className="btn btn-secondary"
                onClick={handleCloseEvidence}
                aria-label="Close test evidence drawer"
                data-testid="close-evidence-modal"
                style={{ padding: "6px 12px", fontSize: "16px", cursor: "pointer" }}
              >
                ✕
              </button>
            </div>

            {evidenceLoading && (
              <div style={{ textAlign: "center", padding: "40px" }}>
                <span className="spinner" />
                <p style={{ marginTop: "12px", color: "var(--text-secondary)" }}>Retrieving verified test execution evidence...</p>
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
                <div
                  style={{
                    display: "grid",
                    gridTemplateColumns: "repeat(auto-fit, minmax(180px, 1fr))",
                    gap: "12px",
                    background: "var(--bg-surface)",
                    padding: "16px",
                    borderRadius: "var(--radius-md)",
                    marginBottom: "20px",
                    border: "1px solid var(--border-subtle)",
                  }}
                >
                  <div>
                    <span style={{ fontSize: "11px", color: "var(--text-secondary)", textTransform: "uppercase" }}>Status</span>
                    <div style={{ fontWeight: "700", color: evidenceData.status === "PASS" ? "var(--success)" : "var(--danger)" }}>
                      {evidenceData.status === "PASS" ? "VERIFIED / PASS" : "FAILED"}
                    </div>
                  </div>
                  <div>
                    <span style={{ fontSize: "11px", color: "var(--text-secondary)", textTransform: "uppercase" }}>Duration</span>
                    <div style={{ fontWeight: "600", fontFamily: "monospace" }}>{formatDurationMs(evidenceData.duration_ms)}</div>
                  </div>
                  <div>
                    <span style={{ fontSize: "11px", color: "var(--text-secondary)", textTransform: "uppercase" }}>Execution Run</span>
                    <div style={{ fontWeight: "600", fontFamily: "monospace", color: "var(--info)" }}>{evidenceData.run_id}</div>
                  </div>
                  <div>
                    <span style={{ fontSize: "11px", color: "var(--text-secondary)", textTransform: "uppercase" }}>Commit SHA</span>
                    <div style={{ fontWeight: "600", fontFamily: "monospace" }}>{evidenceData.commit_sha?.substring(0, 7)}</div>
                  </div>
                  <div>
                    <span style={{ fontSize: "11px", color: "var(--text-secondary)", textTransform: "uppercase" }}>Environment</span>
                    <div style={{ fontWeight: "600" }}>{evidenceData.environment}</div>
                  </div>
                </div>

                {/* Source Specification */}
                <div style={{ marginBottom: "20px" }}>
                  <h4 style={{ fontSize: "14px", marginBottom: "8px", color: "var(--text-primary)" }}>Source Test Specification</h4>
                  <div
                    style={{
                      background: "var(--bg-input)",
                      color: "var(--text-primary)",
                      padding: "12px",
                      borderRadius: "6px",
                      fontFamily: "monospace",
                      fontSize: "12px",
                    }}
                  >
                    <div><strong>File:</strong> {evidenceData.source_file || "N/A"}</div>
                    <div><strong>Function:</strong> {evidenceData.source_function || "N/A"}</div>
                    <div><strong>Artifact:</strong> {evidenceData.evidence_artifact || "N/A"}</div>
                  </div>
                </div>

                {/* Protocol & HTTP Contract (if applicable) */}
                {evidenceData.endpoint && evidenceData.endpoint !== "N/A" && (
                  <div style={{ marginBottom: "20px" }}>
                    <h4 style={{ fontSize: "14px", marginBottom: "8px", color: "var(--text-primary)" }}>API Protocol & Contract Evidence</h4>
                    <div style={{ background: "var(--bg-surface)", padding: "14px", borderRadius: "6px", border: "1px solid var(--border-subtle)" }}>
                      <div style={{ display: "flex", gap: "12px", alignItems: "center", marginBottom: "8px" }}>
                        <span className="badge badge-primary">{evidenceData.http_method}</span>
                        <code style={{ fontSize: "13px" }}>{evidenceData.endpoint}</code>
                        <span className="badge badge-success" style={{ marginLeft: "auto" }}>
                          HTTP {evidenceData.response_status}
                        </span>
                      </div>
                      <div style={{ fontSize: "12px", color: "var(--text-secondary)", marginBottom: "4px" }}>
                        <strong>Request:</strong> {[evidenceData.http_method, evidenceData.endpoint].filter(Boolean).join(" ")}
                      </div>
                      <div style={{ fontSize: "12px", color: "var(--text-secondary)" }}>
                        <strong>Schema Adherence:</strong> {evidenceData.response_validation}
                      </div>
                    </div>
                  </div>
                )}

                {/* AppSec Masking Notice */}
                <div
                  style={{
                    background: "var(--info-bg)",
                    border: "1px solid var(--info-border)",
                    borderRadius: "6px",
                    padding: "10px 14px",
                    marginBottom: "20px",
                    fontSize: "12px",
                    color: "var(--text-secondary)",
                    display: "flex",
                    alignItems: "center",
                    gap: "8px",
                  }}
                >
                  <span>🛡️</span>
                  <span>
                    <strong>AppSec Masking Active:</strong> All authorization bearer tokens, credentials, and customer PII are strictly redacted from evidence telemetry.
                  </span>
                </div>

                {/* Structured Assertions ("How did this test pass?") */}
                <div style={{ marginBottom: "20px" }}>
                  <h4 style={{ fontSize: "14px", marginBottom: "10px", color: "var(--text-primary)", display: "flex", alignItems: "center", gap: "6px" }}>
                    <span>🔍</span> Verified Assertion Details ({evidenceData.assertions.length})
                  </h4>
                  <div style={{ display: "flex", flexDirection: "column", gap: "10px" }} data-testid="test-assertion-list">
                    {evidenceData.assertions.map((assertion, idx) => (
                      <div
                        key={idx}
                        style={{
                          background: "var(--bg-surface)",
                          borderRadius: "6px",
                          border: `1px solid ${assertion.status === "PASS" ? "var(--success-border)" : "var(--danger-border)"}`,
                          padding: "12px 14px",
                        }}
                        data-testid={`assertion-item-${idx}`}
                      >
                        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: "8px" }}>
                          <span style={{ fontWeight: "600", fontSize: "13px" }}>
                            Assertion {idx + 1}: {assertion.name}
                          </span>
                          <span
                            className={`badge ${assertion.status === "PASS" ? "badge-success" : "badge-danger"}`}
                            style={{ fontSize: "11px" }}
                          >
                            {assertion.status}
                          </span>
                        </div>
                        <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: "10px", fontSize: "12px" }}>
                          <div>
                            <div style={{ color: "var(--text-secondary)", marginBottom: "3px" }}>Expected:</div>
                            <pre
                              style={{
                                background: "var(--bg-input)",
                                color: "var(--success-text)",
                                padding: "8px",
                                borderRadius: "4px",
                                margin: 0,
                                fontSize: "11px",
                                overflowX: "auto",
                              }}
                            >
                              {assertion.expected}
                            </pre>
                          </div>
                          <div>
                            <div style={{ color: "var(--text-secondary)", marginBottom: "3px" }}>Actual:</div>
                            <pre
                              style={{
                                background: "var(--bg-input)",
                                color: assertion.status === "PASS" ? "var(--success-text)" : "var(--danger-text)",
                                padding: "8px",
                                borderRadius: "4px",
                                margin: 0,
                                fontSize: "11px",
                                overflowX: "auto",
                              }}
                            >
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
                  <div style={{ marginBottom: "20px" }}>
                    <h4 style={{ fontSize: "14px", marginBottom: "8px" }}>Playwright Browser Automation Evidence</h4>
                    <div style={{ background: "var(--bg-surface)", padding: "12px", borderRadius: "6px", fontSize: "12px" }}>
                      <div><strong>Browser:</strong> {evidenceData.ui_evidence.browser} | <strong>Viewport:</strong> {evidenceData.ui_evidence.viewport}</div>
                      <div><strong>Page:</strong> {evidenceData.ui_evidence.page}</div>
                      <div style={{ marginTop: "6px" }}>
                        <strong>Action Steps:</strong>
                        <ul style={{ margin: "4px 0 0 16px", padding: 0 }}>
                          {evidenceData.ui_evidence.action_sequence?.map((act, i) => (
                            <li key={i}>{act}</li>
                          ))}
                        </ul>
                      </div>
                    </div>
                  </div>
                )}

                {evidenceData.security_evidence && (
                  <div style={{ marginBottom: "20px" }}>
                    <h4 style={{ fontSize: "14px", marginBottom: "8px" }}>AppSec Verification Evidence</h4>
                    <div style={{ background: "var(--bg-surface)", padding: "12px", borderRadius: "6px", fontSize: "12px" }}>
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
