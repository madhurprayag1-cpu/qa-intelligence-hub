"""Deny-default local eligibility evaluation for owner-scoped unattended delivery.

This is NOT an authenticator, merge bot, release workflow, or a permission grant.
Only a separately reviewed, base-trusted integration may supply inputs from
authenticated owner records, complete native GitHub reads and independent review.
Never construct these inputs directly from issues, PR text, candidate files or
model output. The live activation/revocation state must be read before each effect.
"""

from dataclasses import dataclass
from datetime import datetime
import re
import subprocess
from pathlib import Path
from typing import Iterable

REPOSITORY = "madhurprayag1-cpu/qa-intelligence-hub"

# Intentionally narrow first policy version. Expand only via separately approved
# governance change. No executable paths or operational/security documentation.
PRESENTATION_PATH = "frontend/src/components/NotFoundView.css"
ROUTINE_PATHS = frozenset(
    {
        "README.md",
        "docs/DEMO_WALKTHROUGH.md",
        "docs/INTERVIEW_DEMO.md",
        "docs/INTERVIEW_QUESTIONS.md",
        "docs/ARCHITECTURE_PRESENTATION.md",
        PRESENTATION_PATH,
    }
)
_SHA = re.compile(r"[a-f0-9]{40}")
_REQUIREMENT = re.compile(r"[A-Z][A-Z0-9-]{1,63}")


@dataclass(frozen=True)
class Change:
    path: str
    status: str
    presentation_verified: bool = False


@dataclass(frozen=True)
class OwnerScope:
    repository: str
    owner_id: int
    requirement_id: str
    allowed_paths: tuple[str, ...]
    policy_sha: str
    issued_at: datetime
    expires_at: datetime


@dataclass(frozen=True)
class Evidence:
    repository: str
    owner_id: int  # authenticated repository owner ID, not PR author
    requirement_id: str
    base_sha: str
    head_sha: str
    policy_sha: str
    author_id: int
    independent_reviewer_id: int
    trusted_owner_receipt: bool
    native_protections_pass: bool
    exact_revision_ci_pass: bool
    complete_test_evidence: bool
    required_semantic_proof_verified: bool
    zero_required_flakes: bool
    resolved_review_threads: bool
    independent_risk_review: bool
    current_base_head_verified: bool


def _sha(value: object) -> bool:
    return isinstance(value, str) and _SHA.fullmatch(value) is not None


def _positive_id(value: object) -> bool:
    return type(value) is int and value > 0


def _aware(value: object) -> bool:
    return isinstance(value, datetime) and value.tzinfo is not None and value.utcoffset() is not None


_COLOR_LINE = re.compile(r"([ ]*color:[ ]*)var\(--(?:text-primary|text-secondary|primary)\)(;[ ]*)")


def cosmetic_css_only(old: str, new: str) -> bool:
    """Allow only substitutions between existing theme variables on color lines.

    The remainder of this dedicated read-only 404 view stylesheet must be byte
    identical. No path, selector, structure, URL, opacity, hiding, layout,
    font-size, or logic changes. Independent accessibility review is still
    mandatory; this is a risk classifier, not design approval.
    """
    if old == new or len(old) > 16_384 or len(new) > 16_384:
        return False
    before, after = old.splitlines(keepends=True), new.splitlines(keepends=True)
    if len(before) != len(after):
        return False
    for a, b in zip(before, after):
        if a == b:
            continue
        if a.endswith("\n") != b.endswith("\n"):
            return False
        x, y = _COLOR_LINE.fullmatch(a.removesuffix("\n")), _COLOR_LINE.fullmatch(b.removesuffix("\n"))
        if not x or not y or x.groups() != y.groups():
            return False
    return True


def classify_revision_changes(repository: Path, serving_sha: str, candidate_sha: str) -> tuple[Change, ...]:
    """Full serving-to-candidate diff, including all coalesced main commits.

    Invoke only from a clean/read-only trusted checkout. The prior serving SHA
    must come from verified Vercel identity, not a requester. Failure raises and
    the caller must block. This does not itself authorize either effect.
    """
    if not _sha(serving_sha) or not _sha(candidate_sha) or serving_sha == candidate_sha:
        raise ValueError("Missing, invalid or identical exact revisions")

    def git(*args: str) -> bytes:
        result = subprocess.run(["git", "-C", str(repository), *args], capture_output=True, timeout=30, check=False)
        if result.returncode or len(result.stdout) > 1_000_000:
            raise ValueError("Full verified revision diff unavailable")
        return result.stdout

    git("merge-base", "--is-ancestor", serving_sha, candidate_sha)
    data = git("diff", "--no-ext-diff", "--no-renames", "--name-status", "-z", serving_sha, candidate_sha, "--")
    if not data or not data.endswith(b"\0"):
        raise ValueError("Empty or invalid revision diff")
    parts = data[:-1].split(b"\0")
    if len(parts) % 2:
        raise ValueError("Incomplete revision diff")
    changes = []
    for raw_status, raw_path in zip(parts[::2], parts[1::2]):
        path = raw_path.decode("utf-8", errors="strict")
        status = raw_status.decode("ascii")
        regular = False
        if status == "M" and path in ROUTINE_PATHS:
            regular = all(
                git("ls-tree", sha, "--", path).startswith(b"100644 blob ") for sha in (serving_sha, candidate_sha)
            )
        presentation_verified = False
        if regular and path == PRESENTATION_PATH:
            old, new = (git("show", f"{sha}:{path}").decode("utf-8") for sha in (serving_sha, candidate_sha))
            presentation_verified = cosmetic_css_only(old, new)
        changes.append(Change(path, "modified" if regular else status, presentation_verified))
    return tuple(changes)


def eligibility_blockers(
    scope: OwnerScope,
    evidence: Evidence,
    changes: Iterable[Change],
    *,
    now: datetime,
    active: bool,
    revoked: bool,
) -> list[str]:
    """Evaluate routine MERGE eligibility; an empty list is not authorization.

    CI must already be independently verified using all canonical required checks
    and evidence. Runner PASS alone is not semantic proof: the verifier must
    establish required expected/actual assertions from real captured evidence. The caller must bind the review, scope, full native diff and CI
    to exactly these base/head SHAs. Release authorization is separate.
    """
    blockers = []
    if active is not True or revoked is not False:
        blockers.append("Standing policy not active or revoked")
    if not isinstance(scope, OwnerScope) or not isinstance(evidence, Evidence):
        return blockers + ["Missing trusted scope or evidence"]
    if scope.repository != REPOSITORY or evidence.repository != REPOSITORY:
        blockers.append("Repository not authorized")
    if not _positive_id(scope.owner_id) or scope.owner_id != evidence.owner_id or not _positive_id(evidence.owner_id):
        blockers.append("Owner identity mismatch")
    if (
        not isinstance(scope.requirement_id, str)
        or not _REQUIREMENT.fullmatch(scope.requirement_id)
        or scope.requirement_id != evidence.requirement_id
    ):
        blockers.append("Requirement identity missing or mismatched")
    if (
        not all(_aware(t) for t in (now, scope.issued_at, scope.expires_at))
        or not scope.issued_at <= now < scope.expires_at
    ):
        blockers.append("Scope invalid, future-dated or expired")
    if (
        not all(_sha(sha) for sha in (scope.policy_sha, evidence.policy_sha, evidence.base_sha, evidence.head_sha))
        or scope.policy_sha != evidence.policy_sha
        or evidence.base_sha == evidence.head_sha
    ):
        blockers.append("Policy or candidate revision missing or mismatched")
    if (
        not _positive_id(evidence.author_id)
        or not _positive_id(evidence.independent_reviewer_id)
        or evidence.author_id == evidence.independent_reviewer_id
    ):
        blockers.append("Independent reviewer identity missing or not independent")
    for name in (
        "trusted_owner_receipt",
        "native_protections_pass",
        "exact_revision_ci_pass",
        "complete_test_evidence",
        "required_semantic_proof_verified",
        "zero_required_flakes",
        "resolved_review_threads",
        "independent_risk_review",
        "current_base_head_verified",
    ):
        if getattr(evidence, name) is not True:
            blockers.append(f"Missing or failed observation: {name}")
    if (
        not isinstance(scope.allowed_paths, tuple)
        or not scope.allowed_paths
        or not all(isinstance(path, str) and path in ROUTINE_PATHS for path in scope.allowed_paths)
        or len(set(scope.allowed_paths)) != len(scope.allowed_paths)
    ):
        return blockers + ["Scope contains unknown or non-routine paths"]
    seen = set()
    for change in changes:
        if (
            not isinstance(change, Change)
            or not isinstance(change.path, str)
            or change.path not in scope.allowed_paths
            or change.status != "modified"
            or (change.path == PRESENTATION_PATH and change.presentation_verified is not True)
        ):
            blockers.append("Unknown, non-routine or disallowed operation in diff")
        elif change.path in seen:
            blockers.append("Duplicate changed path")
        else:
            seen.add(change.path)
    if not seen:
        blockers.append("No eligible changed paths")
    return blockers
