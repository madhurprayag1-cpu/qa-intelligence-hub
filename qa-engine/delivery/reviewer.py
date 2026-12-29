"""Advisory independent review; cannot grant deployment or merge permission."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
import re

from delivery.intake import Requirement, valid_sha
from delivery.runner import TestEvidence, evaluate_junit, validate_changes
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


@dataclass(frozen=True)
class IndependentReviewEvidence:
    """An independently acquired result; callers, not this record, authenticate it."""

    source_id: str
    verifier_id: str
    run_id: str
    requirement_digest: str
    base_sha: str
    revision: str
    test_source_sha: str
    junit: bytes
    report_digest: str
    exit_code: int


@dataclass(frozen=True)
class PublishEvidenceReview:
    passed: bool
    blockers: tuple[str, ...]
    publication_authorized: bool = False
    release_authorized: bool = False


def review_publish_evidence(
    *,
    requirement: Requirement,
    expected_requirement_digest: str,
    expected_base_sha: str,
    expected_revision: str,
    changed_paths: Iterable[str],
    coding_agent: str,
    trusted_verifier_id: str,
    trusted_source_id: str,
    trusted_run_id: str,
    trusted_test_source_sha: str,
    expected_coverage: Mapping[int, Iterable[tuple[str, str]]],
    record: IndependentReviewEvidence | None,
) -> PublishEvidenceReview:
    """Check independent report provenance and exact case coverage before publishing.

    The calling workflow must independently authenticate the verifier, run,
    source, expected owner-approved requirement and separate immutable test
    snapshot. Never derive these expectations or this report from candidate
    output. An explicit criterion-index to JUnit (classname, name) mapping is
    supplied by that verifier; this function checks completeness, not whether
    the test's semantics really satisfy the criterion. The test source must be
    distinct from the candidate so its tests cannot be silently rewritten by it.
    Even a verified review is evidence only, not authorization to publish.
    """
    blockers = []
    if (
        not isinstance(requirement, Requirement)
        or not valid_digest(expected_requirement_digest)
        or requirement.digest != expected_requirement_digest
        or not valid_sha(expected_base_sha)
        or requirement.base_sha != expected_base_sha
        or not valid_sha(expected_revision)
        or expected_revision == expected_base_sha
    ):
        return PublishEvidenceReview(False, ("Invalid independent requirement or revision context",))
    if (
        not isinstance(coding_agent, str)
        or not coding_agent.strip()
        or not isinstance(trusted_verifier_id, str)
        or not trusted_verifier_id.strip()
        or coding_agent.strip().casefold() == trusted_verifier_id.strip().casefold()
        or not isinstance(trusted_source_id, str)
        or not re.fullmatch(r"[A-Za-z0-9_.:/-]{1,160}", trusted_source_id)
        or not isinstance(trusted_run_id, str)
        or not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", trusted_run_id)
        or not valid_sha(trusted_test_source_sha)
        or trusted_test_source_sha == expected_revision
    ):
        blockers.append("Missing separately trusted verifier, run or immutable test source")
    try:
        validate_changes(changed_paths, requirement.approved_paths)
    except (ValueError, TypeError):
        blockers.append("Candidate path scope failed")
    expected_cases = set()
    if not isinstance(expected_coverage, Mapping) or not requirement.acceptance_criteria:
        blockers.append("Missing independently expected acceptance coverage")
    elif any(type(index) is not int for index in expected_coverage) or set(expected_coverage) != set(
        range(len(requirement.acceptance_criteria))
    ):
        blockers.append("Expected case mapping must cover every acceptance criterion")
    else:
        try:
            for cases in expected_coverage.values():
                cases = tuple(cases)
                if (
                    not cases
                    or any(
                        not isinstance(case, tuple)
                        or len(case) != 2
                        or any(not isinstance(part, str) or not part.strip() for part in case)
                        for case in cases
                    )
                    or len(set(cases)) != len(cases)
                ):
                    raise ValueError("Invalid case identities")
                expected_cases.update(cases)
        except (TypeError, ValueError):
            blockers.append("Expected testcase identities are missing, invalid or duplicated")
    if not isinstance(record, IndependentReviewEvidence):
        blockers.append("Missing independently observed test evidence")
    elif (
        record.source_id != trusted_source_id
        or record.verifier_id != trusted_verifier_id
        or record.run_id != trusted_run_id
        or record.requirement_digest != expected_requirement_digest
        or record.base_sha != expected_base_sha
        or record.revision != expected_revision
        or record.test_source_sha != trusted_test_source_sha
        or not valid_digest(record.report_digest)
    ):
        blockers.append("Independent evidence provenance, revision or digest metadata differs")
    else:
        try:
            evidence = evaluate_junit(
                record.junit, revision=record.revision, run_id=record.run_id, exit_code=record.exit_code
            )
            if evidence.report_digest != record.report_digest or not evidence.passed:
                blockers.append("Independent report bytes or measured outcome failed verification")
            if evidence.total != len(expected_cases) or set(evidence.case_ids) != expected_cases:
                blockers.append("Independent testcase count or identity differs from expected coverage")
        except (TypeError, ValueError):
            blockers.append("Independent report cannot be verified")
    return PublishEvidenceReview(not blockers, tuple(blockers))
