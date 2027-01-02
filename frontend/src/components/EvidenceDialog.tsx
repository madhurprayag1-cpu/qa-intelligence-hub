import { useEffect, useRef, useState } from "react";
import { fetchQATestDetails, fetchQATestHistory, type QATestEvidence, type QAEvidenceAttempt, type QAHistory } from "../api";
import { formatDateTime, formatDurationMs } from "../format";
import { useApiResource } from "../hooks/useApiResource";
import { AsyncBoundary } from "./DataState";
import { ResultBadge } from "./ResultBadge";
import { StoredProofBadge } from "./ProofCoveragePanel";
import { ciRunUrl, compareRevisionUrl, describeResult, exactCiRunUrl, NOT_RECORDED, orNotRecorded, shortSha, sourceRevisionUrl } from "./evidenceFormat";
import "./EvidenceDialog.css";

interface EvidenceDialogProps {
  testId: string;
  /** Run to read the result from; the latest stored run when left out. */
  runId?: string;
  /** Tab shown first. The proof tab when left out. */
  initialTab?: "proof" | "history";
  /** Called after the dialog closed: Close button, Escape or a click outside it. */
  onClose: () => void;
}

/**
 * The stored result of one test. A native modal <dialog>: the browser keeps it
 * in view above the page, keeps focus inside it and closes it on Escape.
 */
export function EvidenceDialog({ testId, runId, initialTab = "proof", onClose }: EvidenceDialogProps) {
  const dialogRef = useRef<HTMLDialogElement>(null);
  const [tab, setTab] = useState<"proof" | "history">(initialTab);
  const [selection, setSelection] = useState<{ originalTest: string; testId: string; runId: string }>();
  const selected = selection?.originalTest === testId ? selection : undefined;
  const selectedTestId = selected?.testId ?? testId;
  const selectedRunId = selected?.runId ?? runId;
  const resource = useApiResource<QATestEvidence>(JSON.stringify([selectedTestId, selectedRunId]), (signal) =>
    fetchQATestDetails(selectedTestId, { runId: selectedRunId, signal })
  );
  const headingRef = useRef<HTMLHeadingElement>(null);
  const evidence = resource.data;

  const retry = () => {
    // The pressed button goes away with the error, so the focus moves to the heading instead of being lost.
    // Focusable only from here on: an opening dialog must still start on the Close button.
    if (headingRef.current) {
      headingRef.current.tabIndex = -1;
      headingRef.current.focus();
    }
    resource.reload();
  };

  useEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog) return;
    if (!dialog.open) dialog.showModal();
    // The content fills the dialog box, so only a click on the backdrop has the dialog as its target.
    const closeOnBackdrop = (event: MouseEvent) => {
      if (event.target === dialog) dialog.close();
    };
    dialog.addEventListener("click", closeOnBackdrop);
    return () => dialog.removeEventListener("click", closeOnBackdrop);
  }, []);

  return (
    <dialog
      ref={dialogRef}
      className="evidence-dialog"
      aria-labelledby="evidence-modal-title"
      onClose={onClose}
      data-testid="test-evidence-modal"
    >
      <div className="ed-content">
        <div className="ed-head">
          <div className="ed-head-text">
            <span className="badge badge-primary">{evidence?.capability_id || testId}</span>
            <h3 id="evidence-modal-title" className="ed-title" ref={headingRef}>
              {evidence?.test_name || "Stored test result"}
            </h3>
          </div>
          <button
            type="button"
            className="btn btn-secondary ed-close"
            onClick={() => dialogRef.current?.close()}
            aria-label="Close test evidence"
            data-testid="close-evidence-modal"
          >
            ✕
          </button>
        </div>

        <AsyncBoundary
          loading={resource.loading}
          loadingLabel="Loading the stored test result…"
          loadingTestId="evidence-loading"
          error={resource.error?.message}
          errorTitle="Test evidence unavailable"
          errorTestId="evidence-load-error"
          onRetry={retry}
        >
          {evidence && (
            <>
              <nav className="ed-tabs" aria-label="Evidence & History">
                <strong>Evidence &amp; History</strong>
                <button type="button" className="btn btn-secondary" aria-pressed={tab === "proof"} onClick={() => setTab("proof")}>Proof</button>
                <button type="button" className="btn btn-secondary" aria-pressed={tab === "history"} onClick={() => setTab("history")}>History</button>
              </nav>
              {tab === "proof" ? <EvidenceBody evidence={evidence} /> : (
                <EvidenceHistory
                  testId={evidence.stable_test_id ?? evidence.test_id ?? selectedTestId}
                  onSelect={(historyTestId, historyRunId) => {
                    setSelection({ originalTest: testId, testId: historyTestId, runId: historyRunId });
                    setTab("proof");
                  }}
                />
              )}
            </>
          )}
        </AsyncBoundary>
      </div>
    </dialog>
  );
}

function EvidenceBody({ evidence }: { evidence: QATestEvidence }) {
  const result = describeResult(evidence.status);
  const runUrl = ciRunUrl(evidence.run_id);
  const assertions = evidence.assertions ?? [];
  const recordedSource = evidence.recorded_source;
  const sourceUrl = sourceRevisionUrl(recordedSource?.path, evidence.commit_sha, recordedSource?.line);
  const proofItems = evidence.proof_items ?? [];
  const attempts = evidence.attempts ?? [];
  const resultTone = result.tone === "success" ? "warning" : result.tone;

  return (
    <div className="evidence-body">
      <dl className="ed-facts">
        <div>
          <dt>Result</dt>
          <dd className={`ed-result is-${resultTone}`} data-testid="evidence-result">
            {result.label}
          </dd>
        </div>
        <div>
          <dt>Duration</dt>
          <dd>{evidence.duration_recorded ? formatDurationMs(evidence.duration_ms) : NOT_RECORDED}</dd>
        </div>
        <div>
          <dt>Recorded at</dt>
          <dd>{evidence.timestamp ? formatDateTime(evidence.timestamp) : NOT_RECORDED}</dd>
        </div>
        <div>
          <dt>Commit</dt>
          <dd>{shortSha(evidence.commit_sha)}</dd>
        </div>
        <div>
          <dt>Environment</dt>
          <dd>{orNotRecorded(evidence.environment)}</dd>
        </div>
        <div>
          <dt>Domain / layer</dt>
          <dd>
            {orNotRecorded(evidence.domain)} / {orNotRecorded(evidence.layer)}
          </dd>
        </div>
        <div className="ed-wide">
          <dt>Run</dt>
          <dd>
            {orNotRecorded(evidence.run_id)}
            {runUrl && (
              <>
                {" "}
                <a href={runUrl} target="_blank" rel="noopener noreferrer" data-testid="evidence-ci-link">
                  Open the CI run on GitHub
                </a>
              </>
            )}
          </dd>
        </div>
      </dl>

      <h4 className="ed-section-title">Validation provenance</h4>
      <div className="ed-box" data-testid="evidence-provenance">
        <div><strong>Test ID:</strong> {orNotRecorded(evidence.stable_test_id ?? evidence.test_id)}</div>
        <div><strong>Revision:</strong> {orNotRecorded(evidence.commit_sha)}</div>
        <div><strong>Runner evidence level:</strong> {orNotRecorded(evidence.evidence_level)}</div>
        <div><strong>Semantic proof status:</strong> {orNotRecorded(evidence.semantic_proof_status)}</div>
        <div><strong>Proof coverage:</strong> {proofItems.length ? "Recorded proof items shown below; inspect their actual contents." : "Incomplete: no independent proof items recorded."}</div>
        <div><strong>Runner report SHA-256:</strong> {orNotRecorded(evidence.evidence_report_sha256)}</div>
        <div><strong>Execution events SHA-256:</strong> {orNotRecorded(evidence.evidence_events_sha256)}</div>
        <p className="ed-note">The stored result is the runner outcome. A runner report or a source reference does not independently establish semantic correctness.</p>
        <p className="ed-note">Raw trace / logs: {runUrl ? "Open the CI run above to locate available reports and logs. Individual trace links are not stored here." : NOT_RECORDED}</p>
      </div>

      <h4 className="ed-section-title">Source</h4>
      <div className="ed-box">
        <div>
          <strong>File:</strong> {orNotRecorded(recordedSource?.path ?? evidence.source_file)}
          {recordedSource?.line != null && <>:{recordedSource.line}</>}
        </div>
        {sourceUrl && <div><a href={sourceUrl} target="_blank" rel="noopener noreferrer" data-testid="evidence-source-link">Inspect recorded source at revision</a></div>}
        {!recordedSource?.path && <p className="ed-note">Source reference may come from the catalog; it is not execution proof.</p>}
        <div>
          <strong>Function:</strong> {orNotRecorded(evidence.source_function)}
        </div>
        <div>
          <strong>Evidence reference:</strong> {orNotRecorded(evidence.evidence_artifact)}
        </div>
      </div>

      <h4 className="ed-section-title">Outcome</h4>
      <div className="ed-box">
        <div>
          <strong>Expected:</strong> {orNotRecorded(evidence.expected_result)}
        </div>
        <div>
          <strong>Actual:</strong> {orNotRecorded(evidence.actual_result)}
        </div>
        {evidence.failure_reason && (
          <div>
            <strong>Failure reason:</strong> {evidence.failure_reason}
          </div>
        )}
        {evidence.defect_association && (
          <div>
            <strong>Defect:</strong> {evidence.defect_association}
          </div>
        )}
      </div>

      {evidence.endpoint && (
        <>
          <h4 className="ed-section-title">HTTP request</h4>
          <div className="ed-box" data-testid="evidence-http">
            <div>
              <strong>Request:</strong> {[evidence.http_method, evidence.endpoint].filter(Boolean).join(" ")}
            </div>
            {evidence.response_status !== null && (
              <div>
                <strong>Response:</strong> HTTP {evidence.response_status}
              </div>
            )}
            {evidence.response_validation && (
              <div>
                <strong>Response check:</strong> {evidence.response_validation}
              </div>
            )}
          </div>
        </>
      )}

      <h4 className="ed-section-title">Execution attempts ({attempts.length})</h4>
      <AttemptList attempts={attempts} />

      <h4 className="ed-section-title">Proof items ({proofItems.length})</h4>
      {proofItems.length ? (
        <ul className="ed-checks" data-testid="evidence-proof-items">
          {proofItems.map((item, idx) => {
            const itemUrl = sourceRevisionUrl(item.path, evidence.commit_sha, item.line);
            return (
              <li className="ed-check" key={idx}>
                <strong>{item.kind}</strong>: {item.description}
                <div><strong>Expected:</strong> {proofValue(item.expected)}</div>
                <div><strong>Actual:</strong> {proofValue(item.actual)}</div>
                {item.path && <div><strong>Location:</strong> {item.path}{item.line != null ? `:${item.line}` : ""}</div>}
                {itemUrl && <a href={itemUrl} target="_blank" rel="noopener noreferrer">Inspect proof source at revision</a>}
              </li>
            );
          })}
        </ul>
      ) : <p className="ed-note">No proof items are stored for this test.</p>}

      <h4 className="ed-section-title">Recorded checks ({assertions.length})</h4>
      {assertions.length === 0 ? (
        <p className="ed-note" data-testid="evidence-no-checks">
          This run stored no per-check details.
        </p>
      ) : (
        <ul className="ed-checks" data-testid="test-assertion-list">
          {assertions.map((assertion, idx) => (
            <li
              key={idx}
              className={`ed-check is-${describeResult(assertion.status).tone}`}
              data-testid={`assertion-item-${idx}`}
            >
              <div className="ed-check-head">
                <strong>{assertion.name}</strong>
                <ResultBadge status={assertion.status} />
              </div>
              <div>
                <strong>Expected:</strong> {assertion.expected}
              </div>
              <div>
                <strong>Actual:</strong> {assertion.actual}
              </div>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

function proofValue(value: string | null | undefined): string {
  return value === "" ? "(empty string)" : value ?? NOT_RECORDED;
}

function AttemptList({ attempts }: { attempts: QAEvidenceAttempt[] }) {
  if (!attempts.length) return <p className="ed-note">Individual attempt records not stored.</p>;
  return (
    <ul className="ed-checks" data-testid="evidence-attempts">
      {attempts.map((attempt, idx) => (
        <li className="ed-check" key={idx}>
          <strong>Attempt {attempt.retry + 1}</strong>: <ResultBadge status={attempt.status} />
          {" · "}{attempt.duration_ms != null ? formatDurationMs(attempt.duration_ms) : NOT_RECORDED}
        </li>
      ))}
    </ul>
  );
}

type HistoryItem = QAHistory["items"][number];
type HistoryResult = NonNullable<HistoryItem["recorded_result"]>;
type HistoryExplanation = NonNullable<HistoryItem["explanation"]>;

function RecordedResult({ result }: { result: HistoryResult | null | undefined }) {
  if (!result) return <p className="ed-note">Expected / actual: {NOT_RECORDED}</p>;
  return (
    <div data-testid="evidence-history-result">
      <div><strong>Expected:</strong> {result.expected ?? NOT_RECORDED}</div>
      <div><strong>Actual:</strong> {result.actual ?? NOT_RECORDED}</div>
      {result.assertion && (
        <div>
          <strong>Assertion</strong>{result.assertion.path ? ` (${result.assertion.path}${result.assertion.line ? `:${result.assertion.line}` : ""})` : ""}: expected {result.assertion.expected}, actual {result.assertion.actual}
        </div>
      )}
    </div>
  );
}

function TransitionExplanation({ explanation }: { explanation: HistoryExplanation }) {
  return (
    <div className="ed-note" data-testid="evidence-history-explanation">
      <strong>Why did it change from FAIL to PASS?</strong>
      <div>{explanation.likely_cause}</div>
      <div>
        Failed run: {explanation.failed_run.failure_reason ?? NOT_RECORDED}. Test file changed:{" "}
        {explanation.test_file_changed === null ? NOT_RECORDED : explanation.test_file_changed ? "yes" : "no"}.
      </div>
      {explanation.commit_count !== null && (
        <details>
          <summary>{explanation.commit_count} commit(s) between the two runs{explanation.commits.length < explanation.commit_count ? ` (first ${explanation.commits.length} shown)` : ""}</summary>
          <ul>
            {explanation.commits.map((commit) => (
              <li key={commit.sha}>
                <a href={`https://github.com/madhurprayag1-cpu/qa-intelligence-hub/commit/${commit.sha}`} target="_blank" rel="noopener noreferrer">{commit.sha.slice(0, 7)}</a>{" "}
                {commit.subject}
                {commit.pr !== null && <> · <a href={`https://github.com/madhurprayag1-cpu/qa-intelligence-hub/pull/${commit.pr}`} target="_blank" rel="noopener noreferrer">PR {commit.pr}</a></>}
              </li>
            ))}
          </ul>
        </details>
      )}
    </div>
  );
}

function EvidenceHistory({ testId, onSelect }: { testId: string; onSelect: (testId: string, runId: string) => void }) {
  const [limit, setLimit] = useState<10 | 20 | 30 | 50>(20);
  const resource = useApiResource<QAHistory>(JSON.stringify([testId, limit]), (signal) =>
    fetchQATestHistory(testId, limit, { signal })
  );
  const history = resource.data;
  return (
    <section aria-label="Test evidence history">
      <h4 className="ed-section-title">Evidence & History</h4>
      <label>
        Recent retained runs{" "}
        <select value={limit} onChange={(event) => setLimit(Number(event.target.value) as 10 | 20 | 30 | 50)} data-testid="evidence-history-limit">
          {[10, 20, 30, 50].map((value) => <option key={value} value={value}>{value}</option>)}
        </select>
      </label>
      <AsyncBoundary loading={resource.loading} error={resource.error?.message} errorTitle="Test history unavailable" onRetry={resource.reload}>
        {history && (
          <>
            <p className="ed-note" data-testid="evidence-history-coverage">
              {history.matched_runs} matching / {history.scanned_runs} scanned runs; {history.retained_runs} retained runs. {history.unreadable_files} unreadable snapshots.
              {" Stored runner outcomes, not independent semantic verification."}
              {!history.history_complete && " Published snapshots are not a complete execution history."}
              {!history.selection_complete && " Requested selection could not be fully inspected."}
            </p>
            {history.items.length > 0 && (
              <p data-testid="evidence-history-summary">
                Last {history.scanned_runs} retained runs: {history.summary.passed} passed, {history.summary.failed} failed, {history.summary.flaky} flaky, {history.summary.retried} with retries, {history.summary.fail_to_pass} fail-to-pass change(s), {history.summary.not_recorded} not recorded, {history.summary.evidence_gap} evidence gap(s).
              </p>
            )}
            {history.items.length === 0 && <p className="ed-note">No retained runs found.</p>}
            <ul className="ed-checks" data-testid="evidence-history-list">
              {history.items.map((item) => {
                const prior = history.items.find((candidate) => candidate.run_id === item.transition_from_run_id);
                const compare = compareRevisionUrl(prior?.commit_sha, item.commit_sha);
                const runAttempt = "run_attempt" in item && typeof item.run_attempt === "number" ? item.run_attempt : null;
                const runUrl = exactCiRunUrl(item.run_id, runAttempt);
                const flaky = "flaky" in item && item.flaky === true;
                return (
                  <li className="ed-check" key={item.run_id}>
                    <div className="ed-check-head">
                      <strong>{item.run_id}</strong>
                      <span>
                        <StoredProofBadge status={item.status} evidenceGap={item.evidence_gap} />
                        {flaky && item.status !== "FLAKY" && <> <ResultBadge status="FLAKY" /></>}
                      </span>
                    </div>
                    <div>{item.timestamp ? formatDateTime(item.timestamp) : NOT_RECORDED} · Commit: {shortSha(item.commit_sha)}{runAttempt != null && <> · Workflow attempt {runAttempt}</>}</div>
                    {item.failure_reason && <div><strong>Failure reason:</strong> {item.failure_reason}</div>}
                    <RecordedResult result={item.recorded_result} />
                    <AttemptList attempts={item.attempts ?? []} />
                    {item.trace && (
                      <p className="ed-note" data-testid="evidence-history-trace">
                        Reports and traces: artifact <code>{item.trace.artifact_name}</code> on the CI run below, while GitHub still retains it. No per-test trace link is stored.
                      </p>
                    )}
                    {item.explanation && <TransitionExplanation explanation={item.explanation} />}
                    <div className="ed-tabs">
                      {item.test_id && ("detail_available" in item && item.detail_available === true) && <button type="button" className="btn btn-secondary" onClick={() => onSelect(item.test_id!, item.run_id)}>View proof</button>}
                      {runUrl && <a href={runUrl} target="_blank" rel="noopener noreferrer">CI run</a>}
                      {item.test_id && !("detail_available" in item && item.detail_available === true) && <span className="ed-note">Summary only; full proof not retained.</span>}
                      {compare && <a href={compare} target="_blank" rel="noopener noreferrer">Compare revisions</a>}
                    </div>
                  </li>
                );
              })}
            </ul>
          </>
        )}
      </AsyncBoundary>
    </section>
  );
}
