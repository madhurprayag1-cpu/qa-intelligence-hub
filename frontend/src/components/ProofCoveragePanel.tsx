import type { ApiSchema } from "../apiContract";
import { describeResult } from "./evidenceFormat";
import "./ProofCoveragePanel.css";

type Coverage = ApiSchema<"QaStoredProofCoverage">;
type SemanticStatus = ApiSchema<"QaStoredCaseProof">["semantic_status"];

/** Stored metadata only: never claim a new release verification. */
export function ProofCoveragePanel({ coverage }: { coverage?: Coverage | null }) {
  return (
    <section className="proof-coverage card" aria-label="Run proof coverage" data-testid="run-proof-coverage">
      <h3>Evidence &amp; History: proof coverage</h3>
      <p>All records in this selected run, regardless of filters. Stored outcomes are not proof of semantic correctness.</p>
      {coverage ? (
        <dl className="proof-coverage-grid">
          <div><dt>Stored runner pass</dt><dd>{coverage.stored_pass}</dd></div>
          <div><dt>Stored fail</dt><dd>{coverage.stored_fail}</dd></div>
          <div><dt>Other stored outcomes</dt><dd>{coverage.stored_other}</dd></div>
          <div><dt>Event-backed records</dt><dd>{coverage.runner_event_backed} / {coverage.total_records}</dd></div>
          <div><dt>Runner evidence unavailable</dt><dd>{coverage.runner_evidence_unavailable}</dd></div>
          <div><dt>Explicit evidence gaps</dt><dd>{coverage.explicit_evidence_gaps}</dd></div>
          <div><dt>Independently verified semantic proof</dt><dd>{coverage.semantic_verified}</dd></div>
          <div><dt>Partial semantic proof</dt><dd>{coverage.semantic_partial}</dd></div>
          <div><dt>Semantic proof unavailable</dt><dd>{coverage.semantic_unavailable}</dd></div>
          <div><dt>Passes with verified proof</dt><dd>{coverage.verified_pass}</dd></div>
          <div><dt>Passes not verified</dt><dd>{coverage.pass_unverified}</dd></div>
        </dl>
      ) : <p data-testid="run-proof-unavailable">Proof coverage not recorded; semantic verification unavailable.</p>}
      <p>Missing proof and evidence gaps do not establish product failure or a valid pass. Inspect each test's evidence and native CI.</p>
    </section>
  );
}

export function StoredProofBadge({
  status, semanticStatus, evidenceGap, className = "", testId, run = false,
}: {
  status: string | null | undefined;
  semanticStatus?: SemanticStatus;
  evidenceGap?: boolean;
  className?: string;
  testId?: string;
  run?: boolean;
}) {
  const result = describeResult(status);
  const pass = result.tone === "success";
  const tone = pass && semanticStatus !== "verified" ? "warning" : result.tone;
  return (
    <span className="proof-badge-group" data-proof-status={semanticStatus ?? "unavailable"}>
      <span className={`badge badge-${tone} ${className}`.trim()} data-testid={testId}>{result.label}</span>
      {pass && <small>{run ? "Stored run" : "Stored runner"} · {semanticStatus === "verified" ? "proof verified" : semanticStatus === "partial" ? "partial proof" : "proof unverified"}</small>}
      {!pass && evidenceGap && <small>Evidence gap; product failure not established</small>}
      {!pass && !evidenceGap && !run && <small>{semanticStatus === "verified" ? "Proof verified" : semanticStatus === "partial" ? "Partial proof" : "Proof unavailable"}</small>}
    </span>
  );
}
