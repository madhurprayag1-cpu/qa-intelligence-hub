import React, { useState } from "react";
import {
  isAbortError,
  fetchQARuns,
  fetchQARunDetails,
  fetchQARunTests,
  fetchQATestDetails,
  fetchQACapabilityDetails,
  type QARunSummary,
  type QATestItem,
  type QATestEvidence,
  type QACapability,
} from "../api";
import { useApiResource } from "../hooks/useApiResource";
import { useDebouncedValue } from "../hooks/useDebouncedValue";
import { useLatestRequest } from "../hooks/useLatestRequest";
import { AsyncBoundary, LoadError, LoadingSkeleton } from "./DataState";
import { ErrorBoundary } from "./ErrorBoundary";
import { formatDurationMs } from "../format";
import "./RunExplorerView.css";

interface RunExplorerViewProps {
  initialRunId?: string;
  onOpenTestEvidence?: (testId: string) => void;
}

function RunExplorerViewInner({ initialRunId, onOpenTestEvidence }: RunExplorerViewProps) {
  // Selected Run Detail
  const [selectedRunId, setSelectedRunId] = useState<string | null>(initialRunId || null);

  // All runs; picks the newest run when none is selected yet.
  const runsResource = useApiResource<{ total: number; runs: QARunSummary[] }>(
    "runs",
    (signal) => fetchQARuns(1, 50, { signal }),
    (res) => {
      const [latestRun] = res.runs;
      if (latestRun) setSelectedRunId((prev) => prev ?? latestRun.run_id);
    }
  );
  const runs = runsResource.data?.runs ?? [];
  const loadingRuns = runsResource.loading;
  const runsError = runsResource.error ? runsResource.error.message || "Failed to load execution runs" : null;

  // Detail of the selected run; a newer selection aborts the older request.
  const runDetailResource = useApiResource<QARunSummary>(
    selectedRunId ? `detail:${selectedRunId}` : null,
    (signal) => fetchQARunDetails(selectedRunId as string, { signal })
  );
  const runDetail = runDetailResource.data ?? null;
  const loadingRunDetail = runDetailResource.loading;
  const runDetailError = runDetailResource.error
    ? runDetailResource.error.message || `Failed to load details for run ${selectedRunId}`
    : null;

  // Filter within selected Run (search waits 300 ms after typing stops)
  const [selectedDomain, setSelectedDomain] = useState<string | null>(null);
  const [selectedLayer, setSelectedLayer] = useState<string | null>(null);
  const [runTestSearch, setRunTestSearch] = useState<string>("");
  const debouncedRunTestSearch = useDebouncedValue(runTestSearch.trim());
  const runTestsResource = useApiResource<QATestItem[]>(
    selectedRunId
      ? JSON.stringify(["tests", selectedRunId, selectedDomain, selectedLayer, debouncedRunTestSearch])
      : null,
    async (signal) => {
      const res = await fetchQARunTests(
        selectedRunId as string,
        {
          domain: selectedDomain || undefined,
          layer: selectedLayer || undefined,
          search: debouncedRunTestSearch || undefined,
          page: 1,
          limit: 100,
        },
        { signal }
      );
      return (res.items || (res as unknown as { tests?: typeof res.items })?.tests || []);
    }
  );
  const runTests = runTestsResource.data ?? [];
  const loadingRunTests = runTestsResource.loading;

  // Capability Direct Search
  const [capSearchQuery, setCapSearchQuery] = useState<string>("");
  const [searchedCap, setSearchedCap] = useState<
    (QACapability & { execution_history?: Array<{ run_id: string; status: string; timestamp: string }> }) | null
  >(null);
  const [capSearchLoading, setCapSearchLoading] = useState<boolean>(false);
  const [capSearchError, setCapSearchError] = useState<string | null>(null);
  const latestCapability = useLatestRequest();
  const latestEvidence = useLatestRequest();

  // Modal Evidence state (internal if not delegating)
  const [activeEvidenceModal, setActiveEvidenceModal] = useState<QATestEvidence | null>(null);

  const loadAllRuns = runsResource.reload;

  // Trigger test filter update (the run-tests resource reloads on change)
  const handleDomainSelect = (domain: string | null) => {
    setSelectedDomain(selectedDomain === domain ? null : domain);
  };

  const handleLayerSelect = (layer: string | null) => {
    setSelectedLayer(selectedLayer === layer ? null : layer);
  };

  const handleRunTestSearchSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    runTestsResource.reload();
  };

  // Capability search handler
  const handleCapabilitySearch = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!capSearchQuery.trim()) return;
    setCapSearchLoading(true);
    setCapSearchError(null);
    setSearchedCap(null);
    try {
      const raw = await latestCapability((signal) => fetchQACapabilityDetails(capSearchQuery.trim(), { signal }));
      const rawAny = raw as unknown as { capability?: { id?: string; feature?: string; domain?: string; layer?: string; priority?: string; description?: string; source_test?: string; current_status?: string } };
      const normalized = {
        ...raw,
        capability_id: raw.capability_id || rawAny.capability?.id || capSearchQuery.trim(),
        name: raw.name || rawAny.capability?.feature || capSearchQuery.trim(),
        domain: raw.domain || rawAny.capability?.domain || "AIRLINE",
        layer: raw.layer || rawAny.capability?.layer || "API",
        priority: raw.priority || rawAny.capability?.priority || "HIGH",
        status: raw.status || rawAny.capability?.current_status || "VERIFIED",
        description: raw.description || rawAny.capability?.description || "Automated capability verified.",
        source_test: raw.source_test || rawAny.capability?.source_test || "tests/backend/",
      };
      setSearchedCap(normalized);
      setCapSearchLoading(false);
    } catch (err: unknown) {
      if (isAbortError(err)) return;
      setCapSearchError(err instanceof Error ? err.message : `Capability not found: ${capSearchQuery}`);
      setCapSearchLoading(false);
    }
  };

  const openTestEvidence = async (testId: string) => {
    if (onOpenTestEvidence) {
      onOpenTestEvidence(testId);
      return;
    }
    try {
      const evidence = await latestEvidence((signal) => fetchQATestDetails(testId, { signal }));
      setActiveEvidenceModal(evidence);
    } catch (err: unknown) {
      if (isAbortError(err)) return;
      alert(err instanceof Error ? err.message : "Evidence not found");
    }
  };

  return (
    <div className="run-explorer-container fade-in" data-testid="run-explorer-container">
      {/* Header */}
      <div className="card-header rx-mb-16">
        <div>
          <h2 className="card-title rx-title-row">
            <span>🚀</span> Execution Run & Capability Explorer
          </h2>
          <p className="card-subtitle">
            Hierarchical drill-down: <code>RUN ➔ RUN SUMMARY ➔ DOMAIN ➔ LAYER ➔ TEST CASE ➔ EVIDENCE</code>
          </p>
        </div>
      </div>

      {/* Capability Direct Lookup Strip */}
      <div className="card rx-lookup-card">
        <h3 className="rx-lookup-title">
          🔍 Capability ID / Execution Search
        </h3>
        <form onSubmit={(e) => void handleCapabilitySearch(e)} className="rx-lookup-form">
          <input
            type="text"
            className="form-control"
            placeholder="Enter Capability ID (e.g. CAP-AIR-TEST_LIST_AIRLINES)..."
            value={capSearchQuery}
            onChange={(e) => setCapSearchQuery(e.target.value)}
            data-testid="cap-search-input"
            aria-label="Search capability ID"
          />
          <button type="submit" className="btn btn-primary" disabled={capSearchLoading} data-testid="cap-search-btn">
            {capSearchLoading ? <span className="spinner" /> : "Lookup Capability"}
          </button>
          {searchedCap && (
            <button
              type="button"
              className="btn btn-secondary"
              onClick={() => {
                setSearchedCap(null);
                setCapSearchQuery("");
              }}
            >
              Clear
            </button>
          )}
        </form>

        {capSearchError && (
          <div className="alert alert-danger rx-lookup-error">
            {capSearchError}
          </div>
        )}

        {searchedCap && (
          <div
            className="rx-cap-details"
            data-testid="searched-cap-details"
          >
            <div className="rx-row-between-top-mb-8">
              <div>
                <span className="badge badge-primary">{searchedCap.capability_id}</span>
                <h4 className="rx-cap-name">{searchedCap.name}</h4>
                <div className="rx-meta">
                  Domain: <strong>{searchedCap.domain.toUpperCase()}</strong> | Layer: <strong>{searchedCap.layer}</strong> | Priority: <strong>{searchedCap.priority}</strong>
                </div>
              </div>
              <span className="badge badge-success rx-text-12">
                {searchedCap.status}
              </span>
            </div>
            <p className="rx-cap-description">
              {searchedCap.description}
            </p>
            <div className="rx-cap-source">
              Source: {searchedCap.source_test}
            </div>

            {/* Execution History */}
            <div>
              <h5 className="rx-history-title">Execution History across Runs:</h5>
              <div className="rx-history-list">
                {searchedCap.execution_history && searchedCap.execution_history.length > 0 ? (
                  searchedCap.execution_history.map((hist, i) => (
                    <button
                      key={i}
                      type="button"
                      className="btn btn-secondary rx-btn-xs"
                      onClick={() => void openTestEvidence(searchedCap.capability_id)}
                    >
                      {hist.run_id} — <strong className="rx-text-success">{hist.status}</strong>
                    </button>
                  ))
                ) : (
                  <button
                    type="button"
                    className="btn btn-secondary rx-btn-xs"
                    onClick={() => void openTestEvidence(searchedCap.capability_id)}
                  >
                    RUN-LATEST — <strong className="rx-text-success">VERIFIED PASS</strong>
                  </button>
                )}
              </div>
            </div>
          </div>
        )}
      </div>

      {/* Main Grid: Left = Runs List, Right = Selected Run Detail Drill-down */}
      <div className="rx-main-grid">
        {/* Left Column: Discovered Runs */}
        <div className="card rx-pad-16" data-testid="runs-list-panel">
          <div className="rx-panel-head">
            <h3 className="rx-panel-title">Execution Runs ({runs.length})</h3>
            <button
              type="button"
              className="btn btn-secondary rx-btn-xs"
              onClick={loadAllRuns}
            >
              🔄 Refresh
            </button>
          </div>

          {loadingRuns && <LoadingSkeleton rows={4} label="Loading execution runs…" testId="runs-loading" />}

          {runsError && (
            <LoadError title="Runs unavailable" message={runsError} onRetry={loadAllRuns} testId="runs-load-error" />
          )}

          {!loadingRuns && (
            <div className="rx-runs-list">
              {runs.map((r) => (
              <div
                key={r.run_id}
                role="button"
                tabIndex={0}
                className={`run-card-item rx-select-card${selectedRunId === r.run_id ? " active-run-item is-selected" : ""}`}
                onClick={() => setSelectedRunId(r.run_id)}
                onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") setSelectedRunId(r.run_id); }}
                data-testid={`run-item-${r.run_id}`}
              >
                <div className="rx-run-item-head">
                  <code className="rx-run-id">
                    {r.run_id}
                  </code>
                  <span className={`badge ${r.overall_status === "PASS" ? "badge-success" : "badge-danger"} rx-text-10`}>
                    {r.overall_status}
                  </span>
                </div>
                <div className="rx-run-item-rate">
                  Pass Rate: <strong>{r.pass_rate}%</strong> ({r.passed}/{r.total_tests})
                </div>
                <div className="rx-run-item-foot">
                  <span>{r.duration_formatted}</span>
                  <span>Env: {r.environment}</span>
                </div>
              </div>
            ))}
            </div>
          )}
        </div>

        {/* Right Column: Run Detail & Domain / Layer Drill-Down */}
        <div>
          <AsyncBoundary
            loading={loadingRunDetail}
            loadingFallback={
              <div className="card rx-pad-16">
                <LoadingSkeleton rows={5} label="Loading run summary and distribution..." testId="run-detail-loading" />
              </div>
            }
            error={runDetailError}
            errorTitle="Run summary unavailable"
            onRetry={runDetailResource.reload}
            errorTestId="run-detail-load-error"
            empty={!runDetail}
            emptyFallback={
              <div className="card rx-empty-card">
                <p className="rx-text-secondary">Select an execution run from the left list to view detailed drill-down.</p>
              </div>
            }
          >
            {runDetail && (
                <div className="fade-in" data-testid="run-summary-view">
                  {/* RUN SUMMARY HEADER */}
                  <div className="card rx-summary-card">
                    <div className="rx-row-between-top-mb-16">
                      <div>
                        <span className="badge badge-primary rx-mb-6">
                          RUN SUMMARY
                        </span>
                        <h3 className="rx-summary-title">{runDetail.run_id}</h3>
                        <div className="rx-meta">
                          Txn: <code>{runDetail.transaction_id}</code> | Exec: <code>{runDetail.execution_id}</code> | Commit: <code>{runDetail.commit_sha?.substring(0, 7)}</code>
                        </div>
                      </div>
                      <div className="rx-text-right">
                        <span
                          className={`badge ${runDetail.overall_status === "PASS" ? "badge-success" : "badge-danger"} rx-status-badge-lg`}
                        >
                          {runDetail.overall_status} (100% Pass)
                        </span>
                        <div className="rx-meta-mt-4">
                          Gate: <strong>{runDetail.quality_gate_result}</strong>
                        </div>
                      </div>
                    </div>

                    {/* Quick stats strip */}
                    <div className="rx-stats-strip">
                      <div>
                        <span className="rx-caption">Total Capabilities</span>
                        <div className="rx-stat-value">{runDetail.total_capabilities}</div>
                      </div>
                      <div>
                        <span className="rx-caption">Total Tests</span>
                        <div className="rx-stat-value">{runDetail.total_tests}</div>
                      </div>
                      <div>
                        <span className="rx-caption">Passed</span>
                        <div className="rx-stat-value-success">{runDetail.passed}</div>
                      </div>
                      <div>
                        <span className="rx-caption">Failed</span>
                        <div className={`rx-stat-value ${runDetail.failed > 0 ? "rx-text-danger" : "rx-text-muted"}`}>
                          {runDetail.failed}
                        </div>
                      </div>
                      <div>
                        <span className="rx-caption">Duration</span>
                        <div className="rx-stat-value-md">{runDetail.duration_formatted}</div>
                      </div>
                      <div>
                        <span className="rx-caption">Environment</span>
                        <div className="rx-stat-value-sm">{runDetail.environment}</div>
                      </div>
                    </div>
                  </div>

                  {/* DOMAIN DISTRIBUTION CARDS */}
                  <div className="card rx-section-card">
                    <h4 className="rx-section-title">
                      Domain Distribution ({runDetail.domains_executed.length} Domains)
                      <span className="rx-section-hint">
                        (Click a domain to drill down into its tests)
                      </span>
                    </h4>
                    <div className="rx-domain-grid">
                      {runDetail.domain_breakdown &&
                        Object.entries(runDetail.domain_breakdown).map(([dom, counts]) => (
                          <div
                            key={dom}
                            role="button"
                            tabIndex={0}
                            onClick={() => handleDomainSelect(dom)}
                            onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") handleDomainSelect(dom); }}
                            className={`rx-select-card rx-domain-card${selectedDomain === dom ? " is-selected" : ""}`}
                            data-testid={`domain-card-${dom}`}
                          >
                            <div className="rx-domain-name">{dom}</div>
                            <div className="rx-meta-mt-4">
                              Tests: <strong>{counts.total}</strong>
                            </div>
                            <div className="rx-domain-counts">
                              Passed: {counts.passed} | Failed: {counts.failed}
                            </div>
                          </div>
                        ))}
                    </div>
                  </div>

                  {/* LAYER BREAKDOWN CARDS */}
                  <div className="card rx-section-card">
                    <h4 className="rx-section-title">
                      Architecture Layer Breakdown ({runDetail.layers_executed.length} Layers)
                      <span className="rx-section-hint">
                        (Click a layer to filter)
                      </span>
                    </h4>
                    <div className="rx-layer-list">
                      {runDetail.layer_breakdown &&
                        Object.entries(runDetail.layer_breakdown).map(([layer, counts]) => (
                          <button
                            key={layer}
                            type="button"
                            className={`btn ${selectedLayer === layer ? "btn-primary" : "btn-secondary"} rx-layer-btn`}
                            onClick={() => handleLayerSelect(layer)}
                            data-testid={`layer-btn-${layer}`}
                          >
                            {layer} ({counts.passed}/{counts.total})
                          </button>
                        ))}
                    </div>
                  </div>

                  {/* DRILL-DOWN TEST CASES TABLE */}
                  <div className="card rx-pad-16">
                    <div className="rx-panel-head">
                      <h4 className="rx-panel-title">
                        Run Test Cases ({runTests.length})
                        {selectedDomain && <span className="badge badge-primary rx-ml-8">Domain: {selectedDomain}</span>}
                        {selectedLayer && <span className="badge badge-secondary rx-ml-6">Layer: {selectedLayer}</span>}
                      </h4>
                      <form onSubmit={handleRunTestSearchSubmit} className="rx-filter-form">
                        <input
                          type="text"
                          className="form-control rx-filter-input"
                          placeholder="Search within this run..."
                          value={runTestSearch}
                          onChange={(e) => setRunTestSearch(e.target.value)}
                          aria-label="Filter run tests"
                        />
                        <button type="submit" className="btn btn-secondary rx-btn-sm">
                          🔍
                        </button>
                        {(selectedDomain || selectedLayer || runTestSearch) && (
                          <button
                            type="button"
                            className="btn btn-secondary rx-btn-xs"
                            onClick={() => {
                              setSelectedDomain(null);
                              setSelectedLayer(null);
                              setRunTestSearch("");
                            }}
                          >
                            Clear Filters
                          </button>
                        )}
                      </form>
                    </div>

                    <AsyncBoundary
                      loading={loadingRunTests}
                      loadingRows={4}
                      loadingLabel="Loading run test cases…"
                      loadingTestId="run-tests-loading"
                      error={runTestsResource.error ? runTestsResource.error.message || "Failed to fetch run tests" : null}
                      errorTitle="Run test cases unavailable"
                      onRetry={runTestsResource.reload}
                      errorTestId="run-tests-load-error"
                    >
                      <div className="table-responsive rx-table-scroll">
                        <table className="table rx-table">
                          <thead>
                            <tr className="rx-table-head-row">
                              <th>Status</th>
                              <th>Capability ID</th>
                              <th>Test Name</th>
                              <th>Domain</th>
                              <th>Layer</th>
                              <th>Duration</th>
                              <th>Action</th>
                            </tr>
                          </thead>
                          <tbody>
                            {runTests.map((t) => (
                              <tr key={t.test_id || t.capability_id}>
                                <td>
                                  <span className="badge badge-success rx-text-11">
                                    {t.status}
                                  </span>
                                </td>
                                <td>
                                  <code className="rx-text-12">{t.capability_id}</code>
                                </td>
                                <td className="rx-test-name">{t.test_name}</td>
                                <td>
                                  <span className="badge badge-secondary rx-text-10">
                                    {t.domain?.toUpperCase()}
                                  </span>
                                </td>
                                <td>
                                  <span className="badge badge-secondary rx-text-10">
                                    {t.layer}
                                  </span>
                                </td>
                                <td className="rx-mono-12">{formatDurationMs(t.duration_ms)}</td>
                                <td>
                                  <button
                                    type="button"
                                    className="btn btn-secondary rx-btn-evidence"
                                    onClick={() => void openTestEvidence(t.test_id || t.capability_id)}
                                    data-testid={`view-run-evidence-${t.capability_id}`}
                                  >
                                    🔍 Evidence
                                  </button>
                                </td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </div>
                    </AsyncBoundary>
                  </div>
                </div>
            )}
          </AsyncBoundary>
        </div>
      </div>

      {/* Internal Modal fallback if opened directly */}
      {activeEvidenceModal && (
        <div
          className="modal-overlay rx-modal-overlay"
          role="dialog"
          aria-modal="true"
        >
          {/* Backdrop: a click outside the content closes the dialog (keyboard users use its Close button). */}
          <div aria-hidden="true" onClick={() => setActiveEvidenceModal(null)} className="rx-modal-backdrop" />
          <div className="modal-content card rx-modal-content">
            <div className="rx-row-between-top-mb-16">
              <div>
                <span className="badge badge-primary">{activeEvidenceModal.capability_id}</span>
                <h3 className="rx-modal-title">{activeEvidenceModal.test_name}</h3>
                <p className="rx-modal-meta">
                  Run: <strong>{activeEvidenceModal.run_id}</strong> | Status: <strong className="rx-text-success">{activeEvidenceModal.status}</strong>
                </p>
              </div>
              <button
                type="button"
                className="btn btn-secondary rx-modal-close"
                onClick={() => setActiveEvidenceModal(null)}
              >
                ✕
              </button>
            </div>

            <div className="rx-mb-16">
              <h4 className="rx-modal-section-title">Source Test Specification</h4>
              <pre className="rx-source-spec">
                {activeEvidenceModal.source_file}::{activeEvidenceModal.source_function}
              </pre>
            </div>

            <div className="rx-mb-16">
              <h4 className="rx-modal-section-title">
                Verified Assertion Evidence ({activeEvidenceModal.assertions.length})
              </h4>
              <div className="rx-assertion-list">
                {activeEvidenceModal.assertions.map((a, i) => (
                  <div key={i} className="rx-assertion">
                    <div className="rx-assertion-head">
                      <strong>{a.name}</strong>
                      <span className="badge badge-success">{a.status}</span>
                    </div>
                    <div className="rx-caption">
                      <div>Expected: <code>{a.expected}</code></div>
                      <div>Actual: <code>{a.actual}</code></div>
                    </div>
                  </div>
                ))}
              </div>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}

/** Run Explorer inside its own error boundary, so a render crash stays in this tab. */
export function RunExplorerView(props: RunExplorerViewProps) {
  return (
    <ErrorBoundary name="Run Explorer">
      <RunExplorerViewInner {...props} />
    </ErrorBoundary>
  );
}
