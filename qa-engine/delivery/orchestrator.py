"""Deterministic dry-run CLI; no provider calls, Git mutations or release actions."""

from __future__ import annotations

import argparse
import time
from dataclasses import asdict, dataclass
import hashlib
import json
from pathlib import Path

from delivery.intake import Requirement, parse_issue
from delivery.state import DeliveryState, advance, initial_state
from delivery.intake import valid_sha
from delivery.runner import CandidateResult, evaluate_junit, validate_proposal, validate_changes
from delivery.reviewer import review
from delivery.github_app import DraftPR, resolve_branch_role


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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--issue-json", type=Path, required=True)
    parser.add_argument("--repository", required=True)
    parser.add_argument("--trusted-owner", required=True)
    parser.add_argument("--base-sha", required=True)
    parser.add_argument("--approved-path", action="append", required=True)
    args = parser.parse_args(argv)
    try:
        with args.issue_json.open(encoding="utf-8") as handle:
            raw = handle.read(64_001)
        if len(raw) > 64_000:
            raise ValueError("Issue payload exceeds input limit")
        requirement = parse_issue(
            json.loads(raw),
            repository=args.repository,
            trusted_owner=args.trusted_owner,
            base_sha=args.base_sha,
            approved_paths=args.approved_path,
        )
    except (OSError, ValueError):
        # Do not echo arbitrary issue text or local paths in errors.
        print(json.dumps({"mode": "dry-run", "status": "BLOCKED", "mutation_performed": False}))
        return 2
    print(json.dumps(dry_run(requirement), sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
