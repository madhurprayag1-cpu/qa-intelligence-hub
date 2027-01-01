"""Deterministic dry-run CLI; no provider calls, Git mutations or release actions."""

from __future__ import annotations

import argparse
import time
from dataclasses import asdict, dataclass
from datetime import datetime
import hashlib
import json
from pathlib import Path

from delivery.intake import Requirement, parse_issue
from delivery.external_task import external_task_packet
from delivery.state import (
    DeliveryState,
    ExecutionEnvelope,
    advance,
    initial_state,
    new_reservation,
    transition_reservation,
    verify_execution_envelope,
)
from delivery.intake import valid_sha
from delivery.runner import CandidateResult, evaluate_junit, validate_proposal, validate_changes
from delivery.reviewer import review
from delivery.github_app import (
    CLAIM_PREFIX,
    DraftPR,
    ExecutionReservation,
    PublicationError,
    reserve_execution,
    resolve_branch_role,
)


def dry_run(requirement: Requirement) -> dict:
    # The requirement digest binds issue text + base + precise approved path list.
    plan = {
        "mode": "dry-run",
        "repository": requirement.repository,
        "issue_number": requirement.issue_number,
        "base_sha": requirement.base_sha,
        "requirement_digest": requirement.digest,
        "approved_paths": list(requirement.approved_paths),
        "acceptance_count": len(requirement.acceptance_criteria),
        "steps": ["INTAKE", "PLANNED", "PATCHED", "TESTED", "REVIEWED", "DRAFTED"],
        "mutation_performed": False,
        "release_authorized": False,
        "publication_authorized": False,
        "next_gate": "Explicit scoped patch authorization and isolated execution are required.",
    }
    if requirement.routing_decision is None:
        plan["routing"] = {"status": "unbound"}
    else:
        decision = requirement.routing_decision
        plan["routing"] = {
            "status": "verified",
            "digest": decision.digest,
            "primary_domain": decision.primary_domain,
            "secondary_domains": list(decision.secondary_domains),
            "decision_type": decision.decision_type,
        }
    digest = hashlib.sha256(json.dumps(plan, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    plan["state"] = advance(initial_state(requirement.digest), "PLANNED", digest).to_dict()
    return plan


@dataclass(frozen=True)
class ExecutionBudget:
    timeout_seconds: int = 120
    max_patch_bytes: int = 64_000

    def __post_init__(self) -> None:
        if type(self.timeout_seconds) is not int or not 1 <= self.timeout_seconds <= 300:
            raise ValueError("Invalid timeout")
        if type(self.max_patch_bytes) is not int or not 1 <= self.max_patch_bytes <= 128_000:
            raise ValueError("Invalid patch-byte limit")


def _digest(value: object) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def execute_candidate(
    requirement: Requirement, *, provider, sandbox, coding_agent: str, reviewing_agent: str, budget: ExecutionBudget
) -> dict:
    """Run the explicitly wired single-attempt candidate pipeline.

    The provider and sandbox are trusted injected adapters, never selected by
    requirement text. They must enforce their own timeout, isolation and budget.
    This coordinator checks elapsed time after each adapter returns (it cannot
    interrupt an arbitrary Python callback). No retry of mutating steps, no
    credentials, live provider, Git push or external PR operation here.
    """
    state = DeliveryState.from_dict(dry_run(requirement)["state"])
    result = {
        "mode": "candidate",
        "requirement_digest": requirement.digest,
        "release_authorized": False,
        "draft_created": False,
        "focused_review_passed": False,
        "independent_review_verified": False,
        "publication_authorized": False,
    }
    started = time.monotonic()

    def check_time() -> None:
        if time.monotonic() - started > budget.timeout_seconds:
            raise ValueError("Candidate execution exceeded time budget")

    def block(reason: str) -> dict:
        blocked = advance(state, "BLOCKED", _digest({"reason": reason}))
        return {**result, "state": blocked.to_dict(), "blocker": reason}

    if requirement.scope_version is not None:
        return block("External task scope cannot enter legacy candidate execution")
    if requirement.risks.strip().rstrip(".").casefold() != "none":
        return block("Pilot requires an explicit no-risk declaration")
    if not coding_agent or not reviewing_agent or coding_agent.casefold() == reviewing_agent.casefold():
        return block("Independent reviewer required")
    try:
        branch_role = resolve_branch_role(requirement.approved_paths)
    except ValueError:
        return block("Approved paths require separate owner-role tasks")
    try:
        proposal = provider(requirement, budget=budget)
        check_time()
        proposed_paths = validate_proposal(proposal, requirement.approved_paths, max_bytes=budget.max_patch_bytes)
        state = advance(state, "PATCHED", _digest(asdict(proposal)))
        candidate = sandbox(requirement, proposal, budget=budget)
        check_time()
        if (
            not isinstance(candidate, CandidateResult)
            or not valid_sha(candidate.revision)
            or candidate.revision == requirement.base_sha
        ):
            return block("No distinct, valid candidate revision")
        changed = validate_changes(candidate.changed_paths, requirement.approved_paths)
        if set(changed) != set(proposed_paths):
            return block("Sandbox output differs from approved proposal")
        tests = candidate.test_result
        if tests.revision != candidate.revision:
            return block("Test revision does not match candidate")
        evidence = evaluate_junit(tests.junit, revision=tests.revision, run_id=tests.run_id, exit_code=tests.exit_code)
        state = advance(state, "TESTED", evidence.report_digest)
        verdict = review(
            expected_revision=candidate.revision,
            requirement_digest=requirement.digest,
            changed_paths=changed,
            approved_paths=requirement.approved_paths,
            coding_agent=coding_agent,
            reviewing_agent=reviewing_agent,
            evidence=evidence,
        )
        if not verdict.passed:
            return block("Focused evidence review failed")
        state = advance(state, "REVIEWED", _digest(asdict(verdict)))
        draft = DraftPR(
            repository=requirement.repository,
            head=f"agent/{branch_role}/delivery-{requirement.issue_number}-{requirement.digest[:8]}",
            expected_head_sha=candidate.revision,
            expected_base_sha=requirement.base_sha,
            title=f"Draft delivery for requirement #{requirement.issue_number}",
            body=f"Requirement digest: {requirement.digest}. Focused evidence: {evidence.report_digest}. Full CI and owner authorization still required.",
        )
        # Intent only; focused candidate tests cannot grant publication authority.
        # An independently authenticated verifier must separately check trusted evidence.
        return {
            **result,
            "state": state.to_dict(),
            "focused_review_passed": True,
            "candidate_revision": candidate.revision,
            "evidence": asdict(evidence),
            "draft_request": {
                **asdict(draft),
                "draft": True,
                "requires_ref_recheck": True,
                "requires_independent_verification": True,
            },
        }
    except (ValueError, OSError, TypeError, AttributeError):
        return block("Candidate adapter or validation failed")


@dataclass(frozen=True)
class TrustedSpendRun:
    """Native run metadata supplied by an independently authenticated caller.

    This structure is not itself evidence of authenticated GitHub provenance.
    """

    repository: str
    actor: str
    run_id: int
    run_attempt: int
    event: str
    ref: str
    workflow_path: str
    head_sha: str
    started_at: datetime


def simulate_reserved_provider_attempt(
    *,
    issue_payload: dict,
    envelope: ExecutionEnvelope,
    approved_envelope_digest: str,
    expected_test_source_sha: str,
    trusted_policy_digest: str,
    trusted_authorization_id: str,
    run: TrustedSpendRun,
    expected_run_id: int,
    clock,
    transport,
    simulate_provider,
) -> dict:
    """Exercise the composed durable-claim contract with synthetic adapters only.

    There is deliberately no real token, default transport, or live-provider
    configuration here. The caller supplies independently observed native run
    metadata, owner authorization and issue/test provenance. The synthetic
    transport exercises the existing adapter's atomic create/readback logic;
    no caller-provided or persisted receipt can resume a spend attempt.
    """
    if not all(callable(item) for item in (clock, transport, simulate_provider)):
        raise ValueError("Explicit synthetic adapters and trusted clock required")
    now = clock()
    if not isinstance(now, datetime) or now.utcoffset() is None:
        raise ValueError("Trusted verification time required")
    initial = new_reservation(envelope)
    data = envelope.to_dict()
    if (
        not isinstance(run, TrustedSpendRun)
        or run.repository != data["repository"]
        or run.actor != data["owner_login"]
        or type(expected_run_id) is not int
        or type(run.run_id) is not int
        or run.run_id != expected_run_id
        or not 1 <= run.run_id < 2**63
        or type(run.run_attempt) is not int
        or run.run_attempt != 1
        or run.event != "workflow_dispatch"
        or run.ref != "refs/heads/main"
        or run.workflow_path != ".github/workflows/requirement-delivery.yml"
        or run.head_sha != data["base_sha"]
        or not isinstance(run.started_at, datetime)
        or run.started_at.utcoffset() is None
        or not datetime.fromisoformat(data["issued_at"]) <= run.started_at <= now
    ):
        raise ValueError("Missing, stale or unexpected first-run native provenance")
    requirement = parse_issue(
        issue_payload,
        repository=run.repository,
        trusted_owner=run.actor,
        base_sha=run.head_sha,
        approved_paths=data["approved_paths"],
    )
    if requirement.issue_number != data["issue_number"] or requirement.risks.strip().rstrip(".").casefold() != "none":
        raise ValueError("Issue or risk declaration differs from approved execution")
    resolve_branch_role(requirement.approved_paths)
    verification = dict(
        approved_envelope_digest=approved_envelope_digest,
        expected_requirement_digest=requirement.digest,
        expected_base_sha=run.head_sha,
        expected_test_source_sha=expected_test_source_sha,
        expected_acceptance_count=len(requirement.acceptance_criteria),
        trusted_policy_digest=trusted_policy_digest,
        trusted_authorization_id=trusted_authorization_id,
    )
    verify_execution_envelope(envelope, now=now, **verification)
    result = {"mode": "synthetic-reserved-spend", "run_id": run.run_id, "live_authorized": False}
    try:
        receipt = reserve_execution(
            repository=run.repository,
            base_sha=run.head_sha,
            envelope_digest=envelope.digest,
            token="synthetic-reservation-demo",
            transport=transport,
        )
        if receipt != ExecutionReservation(
            run.repository, run.head_sha, envelope.digest, CLAIM_PREFIX + envelope.digest
        ):
            raise PublicationError("Unexpected fresh claim receipt")
    except (PublicationError, ValueError, OSError, TypeError, AttributeError):
        # Unknown or colliding claims must never authorize a callback, even if
        # the durable ref may have been created by the failed request.
        return {**result, "status": "CLAIM_UNCONFIRMED", "provider_invoked": False, "replay_authorized": False}
    claim_id = _digest({"run_id": run.run_id, "attempt": run.run_attempt, "ref": receipt.ref})
    reserved = transition_reservation(initial, envelope, phase="RESERVED", claim_id=claim_id, now=now)

    def finish(phase: str, *, invoked: bool, usage: dict | None = None) -> dict:
        # Terminal reconciliation remains valid after expiry. If the clock is
        # unavailable, don't declare success even with a purported usage result.
        try:
            measured = clock()
            if measured < now:
                raise ValueError("Trusted clock moved backward")
            terminal = transition_reservation(
                reserved, envelope, phase=phase, claim_id=claim_id, now=measured, usage=usage
            )
        except Exception:  # noqa: BLE001 - unknown clock/usage must never declare spend complete
            terminal = transition_reservation(
                reserved, envelope, phase="UNKNOWN_SPEND" if invoked else "ABANDONED", claim_id=claim_id, now=now
            )
        return {**result, "status": terminal.phase, "provider_invoked": invoked, "reservation": terminal.to_dict()}

    try:
        fresh = clock()
        if fresh < now:
            raise ValueError("Trusted clock moved backward")
        verify_execution_envelope(envelope, now=fresh, **verification)
    except Exception:  # noqa: BLE001 - any failed pre-invocation verification abandons the claim
        return finish("ABANDONED", invoked=False)
    try:
        usage = simulate_provider(requirement, budget=envelope.to_dict()["provider_budget"])
    except Exception:  # noqa: BLE001 - any provider exception leaves spend uncertain
        return finish("UNKNOWN_SPEND", invoked=True)
    return finish("COMPLETED", invoked=True, usage=usage)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--issue-json", type=Path, required=True)
    parser.add_argument("--repository", required=True)
    parser.add_argument("--trusted-owner", required=True)
    parser.add_argument("--base-sha", required=True)
    parser.add_argument("--approved-path", action="append", required=True)
    parser.add_argument("--routing-receipt-json", type=Path)
    parser.add_argument("--external-task", action="store_true")
    parser.add_argument("--external-plan", action="store_true")
    parser.add_argument("--approved-requirement-digest", default="")
    args = parser.parse_args(argv)
    try:
        with args.issue_json.open(encoding="utf-8") as handle:
            raw = handle.read(64_001)
        if len(raw) > 64_000:
            raise ValueError("Issue payload exceeds input limit")
        receipt = None
        if args.routing_receipt_json is not None:
            with args.routing_receipt_json.open(encoding="utf-8") as handle:
                receipt_raw = handle.read(32_001)
            if len(receipt_raw) > 32_000:
                raise ValueError("Routing receipt exceeds input limit")
            receipt = json.loads(receipt_raw)
            if receipt is None:
                raise ValueError("Routing receipt must be an object")
        requirement = parse_issue(
            json.loads(raw),
            repository=args.repository,
            trusted_owner=args.trusted_owner,
            base_sha=args.base_sha,
            approved_paths=args.approved_path,
            routing_receipt=receipt,
            external_scope=args.external_task or args.external_plan,
        )
        plan = dry_run(requirement)
        if args.external_task or args.external_plan:
            if args.external_task and args.external_plan:
                raise ValueError("Choose one external mode")
            plan["scope_version"] = requirement.scope_version
        if args.external_task:
            plan["external_task"] = external_task_packet(requirement, args.approved_requirement_digest)
    except (OSError, ValueError):
        # Do not echo arbitrary issue text or local paths in errors.
        print(json.dumps({"mode": "dry-run", "status": "BLOCKED", "mutation_performed": False}))
        return 2
    print(json.dumps(plan, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
