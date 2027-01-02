import React, { useState } from "react";
import {
  isAbortError,
  fetchQARuns,
  fetchQARunDetails,
  fetchQARunTests,
  fetchQACapabilityDetails,
  type QARunSummary,
  type QATestEvidence,
  type QATestListResponse,
  type QACapability,
} from "../api";
import { useApiResource } from "../hooks/useApiResource";
import { useDebouncedValue } from "../hooks/useDebouncedValue";
import { useLatestRequest } from "../hooks/useLatestRequest";
import { AsyncBoundary, LoadError, LoadingSkeleton } from "./DataState";
import { onActivationKey } from "../utils/keyboard";
import { ErrorBoundary } from "./ErrorBoundary";
import { EvidenceDialog } from "./EvidenceDialog";
import { ciRunUrl, NOT_RECORDED, orNotRecorded, runStatus, shortSha } from "./evidenceFormat";
import { formatDateTime, formatDurationMs } from "../format";
import { ProofCoveragePanel, StoredProofBadge } from "./ProofCoveragePanel";
import "./RunExplorerView.css";

/** What the lookup shows of one catalog entry; a missing value stays missing. */
interface CapabilityLookup extends Pick<QACapability, "capability_id" | "name"> {
  domain?: string | null;
  layer?: string | null;
  priority?: string | null;
  description?: string | null;
  sourceTest?: string | null;
  latestExecution: QATestEvidence | null;
}

/** The stored duration of a run; 0 means that none was stored. */
function runDuration(run: QARunSummary): string {
  return run.duration_sec > 0 ? run.duration_formatted || formatDurationMs(run.duration_sec * 1000) : NOT_RECORDED;
}

function runDate(run: QARunSummary): string {
  return run.timestamp ? formatDateTime(run.timestamp) : NOT_RECORDED;
}

/** How many entries of a breakdown have at least one test. */
function countWithTests(breakdown: QARunSummary["domain_breakdown"] | undefined): number {
  return Object.values(breakdown ?? {}).filter((counts) => counts.total > 0).length;
}


function runProofStatus(coverage: QARunSummary["proof_coverage"]): "verified" | "partial" | "unavailable" {
  if (!coverage || coverage.total_records === 0) return "unavailable";
  if (coverage.semantic_verified === coverage.total_records && coverage.explicit_evidence_gaps === 0) return "verified";
  return coverage.semantic_partial > 0 || coverage.semantic_verified > 0 ? "partial" : "unavailable";
}

interface RunExplorerViewProps {
  initialRunId?: string;
}

function RunExplorerViewInner({ initialRunId }: RunExplorerViewProps) {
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
  const runUrl = ciRunUrl(runDetail?.run_id);
  const loadingRunDetail = runDetailResource.loading;
  const runDetailError = runDetailResource.error
    ? runDetailResource.error.message || `Failed to load details for run ${selectedRunId}`
    : null;

  // Filter within selected Run (search waits 300 ms after typing stops)
  const [selectedDomain, setSelectedDomain] = useState<string | null>(null);
  const [selectedLayer, setSelectedLayer] = useState<string | null>(null);
  const [runTestSearch, setRunTestSearch] = useState<string>("");
  const debouncedRunTestSearch = useDebouncedValue(runTestSearch.trim());
  const runTestsResource = useApiResource<Pick<QATestListResponse, "items" | "total">>(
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
      const items = res.items || res.tests || [];
      return { items, total: res.total ?? items.length };
    }
  );
  const runTests = runTestsResource.data?.items ?? [];
  const loadingRunTests = runTestsResource.loading;

  // Capability Direct Search
  const [capSearchQuery, setCapSearchQuery] = useState<string>("");
  const [searchedCap, setSearchedCap] = useState<CapabilityLookup | null>(null);
  const [capSearchLoading, setCapSearchLoading] = useState<boolean>(false);
  const [capSearchError, setCapSearchError] = useState<string | null>(null);
  const latestCapability = useLatestRequest();

  // Test whose evidence dialog is open, and the button that gets the focus back when it closes.
  const [openEvidence, setOpenEvidence] = useState<{
    testId: string;
    runId?: string;
    opener: HTMLElement;
  } | null>(null);

  const handleCloseEvidence = () => {
    openEvidence?.opener.focus();
    setOpenEvidence(null);
  };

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
      const { capability, latest_execution } = raw as {
        capability?: {
          domain?: string;
          layer?: string;
          priority?: string;
          description?: string;
          source_test?: string;
        };
        latest_execution?: QATestEvidence | null;
      };
      setSearchedCap({
        capability_id: raw.capability_id || capSearchQuery.trim(),
        name: raw.name || NOT_RECORDED,
        domain: capability?.domain,
        layer: capability?.layer,
        priority: capability?.priority,
        description: capability?.description,
        sourceTest: capability?.source_test,
        latestExecution: latest_execution ?? null,
      });
      setCapSearchLoading(false);
    } catch (err: unknown) {
      if (isAbortError(err)) return;
      setCapSearchError(err instanceof Error ? err.message : `Capability not found: ${capSearchQuery}`);
      setCapSearchLoading(false);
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
            Results stored from CI runs. Pick a run, filter it by domain or layer, then open the evidence of one test.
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
            {capSearchLoading ? <span className="spinner" role="img" aria-label="Loading" /> : "Lookup Capability"}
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
            <span className="badge badge-primary">{searchedCap.capability_id}</span>
            <h4 className="rx-cap-name">{searchedCap.name}</h4>
            <div className="rx-meta">
              Domain: <strong>{orNotRecorded(searchedCap.domain?.toUpperCase())}</strong> | Layer:{" "}
              <strong>{orNotRecorded(searchedCap.layer)}</strong> | Priority:{" "}
              <strong>{orNotRecorded(searchedCap.priority)}</strong>
            </div>
            {searchedCap.description && <p className="rx-cap-description">{searchedCap.description}</p>}
            <div className="rx-cap-source">Source: {orNotRecorded(searchedCap.sourceTest)}</div>

            <h5 className="rx-history-title">Latest stored result</h5>
            {searchedCap.latestExecution ? (
              <LatestResultButton
                execution={searchedCap.latestExecution}
                onOpen={(opener) =>
                  setOpenEvidence({
                    testId: searchedCap.latestExecution?.test_id || searchedCap.capability_id,
                    runId: searchedCap.latestExecution?.run_id,
                    opener,
                  })
                }
              />
            ) : (
              <p className="rx-meta">The latest stored run has no result for this capability.</p>
            )}
          </div>
        )}
      </div>

      {/* Main Grid: Left = Runs List, Right = Selected Run Detail Drill-down */}
      <div className="rx-main-grid">
        {/* Left Column: Discovered Runs */}
        <div className="card rx-pad-16" data-testid="runs-list-panel">
          <div className="rx-panel-head">
            <h3 className="rx-panel-title">Execution Runs{runsResource.data ? ` (${runs.length})` : ""}</h3>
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
                onKeyDown={onActivationKey(() => setSelectedRunId(r.run_id))}
                data-testid={`run-item-${r.run_id}`}
              >
                <div className="rx-run-item-head">
                  <code className="rx-run-id">
                    {r.run_id}
                  </code>
                  <StoredProofBadge status={runStatus(r)} semanticStatus={runProofStatus(r.proof_coverage)} run className="rx-text-10" />
                </div>
                <div className="rx-run-item-rate">
                  {r.total_tests > 0 ? (
                    <>
                      Stored pass rate: <strong>{r.pass_rate}%</strong> ({r.passed}/{r.total_tests})
                    </>
                  ) : (
                    "No tests recorded"
                  )}
                </div>
                <div className="rx-run-item-foot">
                  <span>{runDate(r)}</span>
                  <span>Commit: {shortSha(r.commit_sha)}</span>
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
                          Commit: <code>{shortSha(runDetail.commit_sha)}</code> | Date: {runDate(runDetail)}
                          {runUrl && (
                            <>
                              {" | "}
                              <a href={runUrl} target="_blank" rel="noopener noreferrer" data-testid="run-ci-link">
                                Open the CI run on GitHub
                              </a>
                            </>
                          )}
                        </div>
                      </div>
                      <div className="rx-text-right">
                        <StoredProofBadge status={runStatus(runDetail)} semanticStatus={runProofStatus(runDetail.proof_coverage)} run className="rx-status-badge-lg" testId="run-result" />
                        <div className="rx-meta-mt-4">
                          {runDetail.passed} of {runDetail.total_tests} tests passed (stored outcomes)
                        </div>
                      </div>
                    </div>

                    {/* Quick stats strip */}
                    <div className="rx-stats-strip">
                      <div>
                        <span className="rx-caption">Total Tests</span>
                        <div className="rx-stat-value">{runDetail.total_tests}</div>
                      </div>
                      <div>
                        <span className="rx-caption">Stored pass</span>
                        <div className="rx-stat-value-warning">{runDetail.passed}</div>
                      </div>
                      <div>
                        <span className="rx-caption">Failed</span>
                        <div className={`rx-stat-value ${runDetail.failed > 0 ? "rx-text-danger" : "rx-text-muted"}`}>
                          {runDetail.failed}
                        </div>
                      </div>
                      <div>
                        <span className="rx-caption">Skipped / Blocked</span>
                        <div className="rx-stat-value">{runDetail.skipped + runDetail.blocked}</div>
                      </div>
                      <div>
                        <span className="rx-caption">Duration</span>
                        <div className="rx-stat-value-md">{runDuration(runDetail)}</div>
                      </div>
                      <div>
                        <span className="rx-caption">Environment</span>
                        <div className="rx-stat-value-sm">{orNotRecorded(runDetail.environment)}</div>
                      </div>
                    </div>
                  </div>

                  <ProofCoveragePanel coverage={runDetail.proof_coverage} />

                  {/* DOMAIN DISTRIBUTION CARDS */}
                  <div className="card rx-section-card">
                    <h4 className="rx-section-title">
                      Domain Distribution ({countWithTests(runDetail.domain_breakdown)} with tests){" "}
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
                            onKeyDown={onActivationKey(() => handleDomainSelect(dom))}
                            className={`rx-select-card rx-domain-card${selectedDomain === dom ? " is-selected" : ""}`}
                            data-testid={`domain-card-${dom}`}
                          >
                            <div className="rx-domain-name">{dom}</div>
                            <div className="rx-meta-mt-4">
                              Tests: <strong>{counts.total}</strong>
                            </div>
                            <div className={`rx-domain-counts${counts.failed > 0 ? " rx-text-danger" : ""}`}>
                              Passed: {counts.passed} | Failed: {counts.failed}
                            </div>
                          </div>
                        ))}
                    </div>
                  </div>

                  {/* LAYER BREAKDOWN CARDS */}
                  <div className="card rx-section-card">
                    <h4 className="rx-section-title">
                      Layer Breakdown ({countWithTests(runDetail.layer_breakdown)} with tests){" "}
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
                        Run Test Cases
                        {runTestsResource.data && ` (showing ${runTests.length} of ${runTestsResource.data.total})`}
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
                                  <StoredProofBadge status={t.status} semanticStatus={t.proof?.semantic_status} evidenceGap={t.proof?.evidence_gap} className="rx-text-11" />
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
                                    onClick={(e) =>
                                      setOpenEvidence({
                                        testId: t.test_id || t.capability_id,
                                        runId: runDetail.run_id,
                                        opener: e.currentTarget,
                                      })
                                    }
                                    aria-label={`View evidence for ${t.capability_id}`}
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

      {openEvidence && (
        <EvidenceDialog testId={openEvidence.testId} runId={openEvidence.runId} onClose={handleCloseEvidence} />
      )}
    </div>
  );
}

function LatestResultButton({
  execution,
  onOpen,
}: {
  execution: QATestEvidence;
  onOpen: (opener: HTMLElement) => void;
}) {
  return (
    <button
      type="button"
      className="btn btn-secondary rx-btn-xs"
      onClick={(e) => onOpen(e.currentTarget)}
      data-testid="cap-latest-result"
    >
      {execution.run_id}: <StoredProofBadge status={execution.status} semanticStatus={execution.semantic_proof_status === "partial" ? "partial" : "unavailable"} />
      {execution.timestamp && ` (${formatDateTime(execution.timestamp)})`}
    </button>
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
