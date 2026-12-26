import { useEffect, useRef } from "react";
import { fetchQATestDetails, type QATestEvidence } from "../api";
import { formatDateTime, formatDurationMs } from "../format";
import { useApiResource } from "../hooks/useApiResource";
import { AsyncBoundary } from "./DataState";
import { ResultBadge } from "./ResultBadge";
import { ciRunUrl, describeResult, NOT_RECORDED, orNotRecorded, shortSha } from "./evidenceFormat";
import "./EvidenceDialog.css";

interface EvidenceDialogProps {
  testId: string;
  /** Run to read the result from; the latest stored run when left out. */
  runId?: string;
  /** Called after the dialog closed: Close button, Escape or a click outside it. */
  onClose: () => void;
}

/**
 * The stored result of one test. A native modal <dialog>: the browser keeps it
 * in view above the page, keeps focus inside it and closes it on Escape.
 */
export function EvidenceDialog({ testId, runId, onClose }: EvidenceDialogProps) {
  const dialogRef = useRef<HTMLDialogElement>(null);
  const resource = useApiResource<QATestEvidence>(JSON.stringify([testId, runId]), (signal) =>
    fetchQATestDetails(testId, { runId, signal })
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
          {evidence && <EvidenceBody evidence={evidence} />}
        </AsyncBoundary>
      </div>
    </dialog>
  );
}

function EvidenceBody({ evidence }: { evidence: QATestEvidence }) {
  const result = describeResult(evidence.status);
  const runUrl = ciRunUrl(evidence.run_id);
  const assertions = evidence.assertions ?? [];

  return (
    <div className="evidence-body">
      <dl className="ed-facts">
        <div>
          <dt>Result</dt>
          <dd className={`ed-result is-${result.tone}`} data-testid="evidence-result">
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

      <h4 className="ed-section-title">Source</h4>
      <div className="ed-box">
        <div>
          <strong>File:</strong> {orNotRecorded(evidence.source_file)}
        </div>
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
