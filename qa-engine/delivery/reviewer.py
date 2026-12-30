"""Advisory independent review; cannot grant deployment or merge permission."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime
import hashlib
import io
import json
import re
import zipfile

from delivery.intake import Requirement, valid_sha
from delivery.runner import TestEvidence, evaluate_junit, validate_changes
from delivery.state import ExecutionEnvelope, valid_digest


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


@dataclass(frozen=True)
class TrustedAcceptanceRun:
    """Native observation, supplied only by an authenticated control-plane reader.

    The reader must fetch the run, verifier job and artifact from GitHub, check
    the owner-dispatched trusted workflow and artifact ownership, and normalize
    its native SHA-256 digest to 64 lowercase hex characters. Never construct
    this object from candidate or artifact assertions.
    """

    repository: str
    workflow_path: str
    workflow_sha: str
    actor: str
    run_id: int
    run_attempt: int
    job_id: int
    artifact_id: int
    artifact_sha256: str
    started_at: datetime
    completed_at: datetime
    conclusion: str


def acceptance_coverage_digest(envelope: ExecutionEnvelope) -> str:
    """Hash the exact criterion-to-case mapping in the canonical owner envelope."""
    if ExecutionEnvelope.from_json(envelope.canonical_json) != envelope:
        raise ValueError("Noncanonical owner envelope")
    coverage = envelope.to_dict()["expected_coverage"]
    canonical = json.dumps(coverage, ensure_ascii=True, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _unique_receipt(pairs: list[tuple[str, object]]) -> dict:
    result: dict = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate receipt field")
        result[key] = value
    return result


def _acceptance_archive(raw: bytes) -> tuple[dict, bytes]:
    """Read only expected bounded files; never extract an artifact to disk."""
    if not isinstance(raw, bytes) or not 0 < len(raw) <= 4_000_000:
        raise ValueError("Invalid bounded acceptance archive")
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        entries = archive.infolist()
        limits = {"receipt.json": 16_000, "junit.xml": 2_000_000}
        if len(entries) != 2 or {entry.filename for entry in entries} != set(limits):
            raise ValueError("Unexpected or duplicated acceptance artifact paths")
        for entry in entries:
            mode = (entry.external_attr >> 16) & 0o170000
            if (entry.is_dir() or mode not in (0, 0o100000) or entry.flag_bits & 1
                    or not 0 < entry.file_size <= limits[entry.filename]):
                raise ValueError("Invalid acceptance artifact entry")
        receipt = json.loads(archive.read("receipt.json"), object_pairs_hook=_unique_receipt)
        report = archive.read("junit.xml")
    if not isinstance(receipt, dict):
        raise ValueError("Invalid acceptance receipt")
    return receipt, report


def review_authenticated_acceptance(
    *,
    requirement: Requirement,
    envelope: ExecutionEnvelope,
    approved_envelope_digest: str,
    expected_revision: str,
    expected_tree_sha: str,
    changed_paths: Iterable[str],
    coding_agent: str,
    trusted_run: TrustedAcceptanceRun | None,
    artifact_zip: bytes,
    expected_run_id: int,
    expected_run_attempt: int,
    expected_job_id: int,
    expected_artifact_id: int,
    trusted_workflow_path: str,
    trusted_workflow_sha: str,
    now: datetime,
) -> PublishEvidenceReview:
    """Bind downloaded native artifact bytes to owner, exact candidate and run.

    This is a fail-closed *verification contract*, not a GitHub authenticator.
    Its caller must authenticate the owner-approved envelope, candidate's
    actual tree and sole parent, and the verifier's native run/job/artifact
    metadata using the control plane. The trusted verifier must execute tests
    from the immutable approved test source and generate report/receipt outside
    candidate control; merely renaming candidate-generated XML is insufficient.
    A passing result never authorizes a write, merge, release or a replay.
    """
    denied = PublishEvidenceReview(False, ("Missing or mismatched authenticated acceptance evidence",))
    try:
        if not isinstance(requirement, Requirement) or not isinstance(trusted_run, TrustedAcceptanceRun):
            return denied
        if not isinstance(envelope, ExecutionEnvelope):
            return denied
        data = envelope.to_dict()
        if (ExecutionEnvelope.from_json(envelope.canonical_json) != envelope
                or not valid_digest(approved_envelope_digest) or envelope.digest != approved_envelope_digest
                or data["repository"] != requirement.repository or data["issue_number"] != requirement.issue_number
                or data["requirement_digest"] != requirement.digest or data["base_sha"] != requirement.base_sha
                or tuple(data["approved_paths"]) != requirement.approved_paths
                or data["acceptance_count"] != len(requirement.acceptance_criteria)
                or not valid_sha(expected_revision) or expected_revision == requirement.base_sha
                or not valid_sha(expected_tree_sha) or data["test_source_sha"] == expected_revision):
            return denied
        if (not isinstance(trusted_workflow_path, str)
                or not re.fullmatch(r"\.github/workflows/[A-Za-z0-9_-]+\.ya?ml", trusted_workflow_path)
                or trusted_workflow_sha != requirement.base_sha
                or trusted_run.repository != requirement.repository
                or trusted_run.workflow_path != trusted_workflow_path
                or trusted_run.workflow_sha != trusted_workflow_sha
                or trusted_run.actor != data["owner_login"]
                or trusted_run.conclusion != "success"):
            return denied
        for observed, expected in (
            (trusted_run.run_id, expected_run_id), (trusted_run.run_attempt, expected_run_attempt),
            (trusted_run.job_id, expected_job_id), (trusted_run.artifact_id, expected_artifact_id),
        ):
            if type(observed) is not int or type(expected) is not int or observed <= 0 or observed != expected:
                return denied
        if any(not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None
               for value in (now, trusted_run.started_at, trusted_run.completed_at)):
            return denied
        issued = datetime.fromisoformat(data["issued_at"].replace("Z", "+00:00"))
        expires = datetime.fromisoformat(data["expires_at"].replace("Z", "+00:00"))
        if not issued <= trusted_run.started_at <= trusted_run.completed_at <= now < expires:
            return denied
        if (not isinstance(artifact_zip, bytes) or not 0 < len(artifact_zip) <= 4_000_000
                or not valid_digest(trusted_run.artifact_sha256)
                or hashlib.sha256(artifact_zip).hexdigest() != trusted_run.artifact_sha256):
            return denied
        receipt, report = _acceptance_archive(artifact_zip)
        expected = {
            "envelope_digest": approved_envelope_digest, "requirement_digest": requirement.digest,
            "base_sha": requirement.base_sha, "revision": expected_revision, "tree_sha": expected_tree_sha,
            "parent_sha": requirement.base_sha, "test_source_sha": data["test_source_sha"],
            "coverage_digest": acceptance_coverage_digest(envelope), "run_id": expected_run_id,
            "run_attempt": expected_run_attempt, "job_id": expected_job_id,
            "report_digest": hashlib.sha256(report).hexdigest(), "exit_code": 0,
        }
        if (set(receipt) != set(expected)
                or any(type(receipt[key]) is not type(value) or receipt[key] != value
                       for key, value in expected.items())):
            return denied
        source = f"{trusted_run.workflow_path}:{trusted_run.artifact_id}"
        verifier = f"{trusted_run.workflow_path}:{trusted_run.job_id}"
        run_id = f"{trusted_run.run_id}-{trusted_run.run_attempt}"
        record = IndependentReviewEvidence(
            source_id=source, verifier_id=verifier, run_id=run_id,
            requirement_digest=requirement.digest, base_sha=requirement.base_sha, revision=expected_revision,
            test_source_sha=data["test_source_sha"], junit=report, report_digest=receipt["report_digest"], exit_code=0,
        )
        return review_publish_evidence(
            requirement=requirement, expected_requirement_digest=requirement.digest,
            expected_base_sha=requirement.base_sha, expected_revision=expected_revision,
            changed_paths=changed_paths, coding_agent=coding_agent, trusted_verifier_id=verifier,
            trusted_source_id=source, trusted_run_id=run_id, trusted_test_source_sha=data["test_source_sha"],
            expected_coverage={item["criterion_index"]: tuple(tuple(case) for case in item["case_ids"])
                               for item in data["expected_coverage"]},
            record=record,
        )
    except (ValueError, TypeError, KeyError, UnicodeError, AttributeError, OSError, RuntimeError,
            NotImplementedError, zipfile.BadZipFile, OverflowError, RecursionError):
        return denied
