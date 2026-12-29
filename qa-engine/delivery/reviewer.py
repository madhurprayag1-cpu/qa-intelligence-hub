"""Advisory independent review; cannot grant deployment or merge permission."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable

from delivery.intake import valid_sha
from delivery.runner import TestEvidence, validate_changes
from delivery.state import valid_digest


@dataclass(frozen=True)
class ReviewResult:
    passed: bool
    blockers: tuple[str, ...]
    release_authorized: bool = False


def review(
    *,
    expected_revision: str,
    requirement_digest: str,
    changed_paths: Iterable[str],
    approved_paths: Iterable[str],
    coding_agent: str,
    reviewing_agent: str,
    evidence: TestEvidence | None,
) -> ReviewResult:
    """Evaluate a trusted runner's record, not model-generated assertions.

    The calling integration must independently verify identities, revision and
    artifact provenance. This focused check is not a complete CI or release gate.
    """
    blockers = []
    if not valid_sha(expected_revision) or not valid_digest(requirement_digest):
        blockers.append("Invalid requirement or candidate identity")
    if not coding_agent or not reviewing_agent or coding_agent.casefold() == reviewing_agent.casefold():
        blockers.append("Independent reviewer required")
    try:
        validate_changes(changed_paths, approved_paths)
    except ValueError:
        blockers.append("Candidate path scope failed")
    if (
        evidence is None
        or evidence.revision != expected_revision
        or not valid_digest(evidence.report_digest)
        or not evidence.passed
    ):
        blockers.append("Missing, stale, or non-passing focused test evidence")
    return ReviewResult(not blockers, tuple(blockers))
