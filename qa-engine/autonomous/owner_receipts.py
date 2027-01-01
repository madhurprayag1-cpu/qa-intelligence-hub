"""Read-only native GitHub owner-scope receipt verification (not activation).

Only a base-trusted caller may supply enrollment IDs, policy SHA and pinned
receipt identity from protected state. Public text is data, not authority.
No communication, account change, merge, release or storage writes occur here.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import hashlib
import json
import re
import subprocess
from typing import Callable

from autonomous.unattended_policy import OwnerScope, REPOSITORY, ROUTINE_PATHS
from delivery.intake import _sections

OWNER_LOGIN = "madhurprayag1-cpu"
# Stable public numeric identifiers independently observed from native repository
# metadata. Any account/repository transfer needs separate governance approval.
OWNER_ID = 319749839
REPOSITORY_ID = 1388965427
SCOPE_PREFIX = "QA-HUB-OWNER-SCOPE-V1\n"
REVOKE_PREFIX = "QA-HUB-OWNER-REVOKE-V1\n"
_SHA = re.compile(r"[a-f0-9]{40}")
_DIGEST = re.compile(r"[a-f0-9]{64}")
MAX_AGE = timedelta(days=7)
MAX_ATTEMPTS = 3
MAX_RUNTIME_SECONDS = 7200
MAX_COMMENT_PAGES = 20
MAX_RESPONSE_BYTES = 8_000_000
_SCOPE_FIELDS = {
    "repository",
    "repository_id",
    "owner_id",
    "issue_number",
    "issue_id",
    "requirement_digest",
    "base_sha",
    "allowed_paths",
    "operations",
    "purpose",
    "risk",
    "policy_sha",
    "expires_at",
    "max_attempts",
    "max_runtime_seconds",
    "max_spend_usd_cents",
    "free_only",
}
NativeGet = Callable[[str], dict | list]


class ReceiptBlocked(ValueError):
    """Authentication, scope, freshness or revocation cannot be proven."""


class ReceiptRevoked(ReceiptBlocked):
    """Owner revocation signal: caller must persist its protected tombstone."""

    def __init__(self, comment_id: int):
        super().__init__("Owner scope was revoked by native marker or protected tombstone")
        self.comment_id = comment_id


def require(condition: bool, message: str) -> None:
    if not condition:
        raise ReceiptBlocked(message)


def _id(value: object) -> bool:
    return type(value) is int and value > 0


def _sha(value: object) -> bool:
    return isinstance(value, str) and _SHA.fullmatch(value) is not None


def _digest(value: object) -> bool:
    return isinstance(value, str) and _DIGEST.fullmatch(value) is not None


def _exact_timestamp(value: object) -> datetime:
    require(
        isinstance(value, str) and bool(re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", value)),
        "Missing or malformed UTC timestamp",
    )
    try:
        return datetime.strptime(str(value), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError as exc:
        raise ReceiptBlocked("Invalid UTC timestamp") from exc


def _unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result, "Duplicate JSON field")
        result[key] = value
    return result


def _document(text: str, prefix: str) -> dict:
    require(
        isinstance(text, str) and text.startswith(prefix) and len(text) <= 16000, "Missing or invalid receipt record"
    )
    try:
        result = json.loads(text[len(prefix) :], object_pairs_hook=_unique_pairs)
    except (ValueError, TypeError) as exc:
        raise ReceiptBlocked("Invalid receipt JSON") from exc
    require(isinstance(result, dict), "Receipt is not a JSON object")
    return result


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class Enrollment:
    """Pinned by trusted owner enrollment outside candidate files."""

    repository_id: int
    owner_id: int
    policy_sha: str


@dataclass(frozen=True)
class Pin:
    """Protected carry-forward identity; edits of any content cannot reauthorize."""

    comment_id: int
    body_digest: str
    issued_at: datetime


@dataclass(frozen=True)
class Receipt:
    scope: OwnerScope
    requirement_digest: str
    issue_number: int
    issue_id: int
    repository_id: int
    base_sha: str
    purpose: str
    max_attempts: int
    max_runtime_seconds: int
    pin: Pin
    pinned_for_effect: bool


def _owner(user: object, enrollment: Enrollment) -> bool:
    return (
        isinstance(user, dict)
        and _id(user.get("id"))
        and user["id"] == enrollment.owner_id
        and user.get("login") == OWNER_LOGIN
        and user.get("type") == "User"
    )


def _repo(meta: object, enrollment: Enrollment) -> None:
    require(
        isinstance(meta, dict)
        and _id(meta.get("id"))
        and meta["id"] == enrollment.repository_id
        and meta.get("full_name") == REPOSITORY
        and _owner(meta.get("owner"), enrollment)
        and meta.get("default_branch") == "main"
        and meta.get("archived") is False,
        "Native repository owner, identity or lifecycle mismatch",
    )


def owner_requirement_digest(issue: dict, enrollment: Enrollment, issue_number: int) -> str:
    """Exact raw title/body digest, separate from the planner requirement digest."""
    require(
        _id(issue_number)
        and issue.get("number") == issue_number
        and _id(issue.get("id"))
        and issue.get("state") == "open"
        and "pull_request" not in issue
        and "performed_via_github_app" in issue
        and issue["performed_via_github_app"] is None
        and issue.get("author_association") == "OWNER"
        and _owner(issue.get("user"), enrollment)
        and issue.get("repository_url") == f"https://api.github.com/repos/{REPOSITORY}",
        "Requirement is not a currently open native owner-authored issue",
    )
    title, body = issue.get("title"), issue.get("body")
    require(
        isinstance(title, str) and bool(title.strip()) and len(title) <= 256 and isinstance(body, str),
        "Missing explicit requirement text",
    )
    try:
        fields = _sections(body)
    except (ValueError, TypeError) as exc:
        raise ReceiptBlocked("Requirement is not an explicit feature request") from exc
    criteria = [
        line[2:].strip()
        for line in fields["Testable acceptance criteria"].splitlines()
        if line.startswith("- ") and line[2:].strip()
    ]
    require(
        bool(criteria) and len(criteria) <= 20 and len(set(criteria)) == len(criteria),
        "Requirement lacks unique observable acceptance criteria",
    )
    require(
        fields.get("Risks and dependencies", "").strip().rstrip(".").casefold() == "none",
        "Routine receipt requires explicit low-risk/no-dependency requirement",
    )
    exact = json.dumps(
        {
            "repository": REPOSITORY,
            "repository_id": enrollment.repository_id,
            "owner_id": enrollment.owner_id,
            "issue_number": issue_number,
            "issue_id": issue["id"],
            "title": title,
            "body": body,
        },
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return _hash(exact)


def _owner_comment(comment: object, enrollment: Enrollment, issue_number: int) -> bool:
    return (
        isinstance(comment, dict)
        and _id(comment.get("id"))
        and _owner(comment.get("user"), enrollment)
        and comment.get("author_association") == "OWNER"
        and "performed_via_github_app" in comment
        and comment["performed_via_github_app"] is None
        and comment.get("issue_url") == f"https://api.github.com/repos/{REPOSITORY}/issues/{issue_number}"
    )


def verify_records(
    *,
    enrollment: Enrollment,
    issue: dict,
    comments: list[dict],
    issue_number: int,
    purpose: str,
    expected_base_sha: str,
    expected_paths: tuple[str, ...],
    now: datetime,
    pinned: Pin | None,
    revoked_ids: frozenset[int],
) -> Receipt:
    """Verify records obtained by trusted native reads; never use supplied event JSON.

    Enrollment with pinned=None produces a verified pin for external durable
    storage, not permission to act. Subsequent consequential checks must use
    that protected pin. Observed revocations must be durably tombstoned by the
    orchestrator, never cleared when a revocation comment disappears.
    """
    require(
        isinstance(enrollment, Enrollment)
        and enrollment.repository_id == REPOSITORY_ID
        and enrollment.owner_id == OWNER_ID
        and _id(enrollment.repository_id)
        and _id(enrollment.owner_id)
        and _sha(enrollment.policy_sha),
        "Missing protected enrollment identity",
    )
    require(
        isinstance(now, datetime) and now.tzinfo is not None and now.utcoffset() is not None,
        "Missing trusted verification clock",
    )
    require(purpose in {"merge", "release"} and _sha(expected_base_sha), "Invalid expected operation or base")
    require(
        isinstance(expected_paths, tuple)
        and bool(expected_paths)
        and all(isinstance(path, str) and path in ROUTINE_PATHS for path in expected_paths)
        and len(set(expected_paths)) == len(expected_paths),
        "Expected path scope is not routine",
    )
    require(
        isinstance(revoked_ids, frozenset) and all(_id(x) for x in revoked_ids), "Missing protected revocation state"
    )
    requirement_digest = owner_requirement_digest(issue, enrollment, issue_number)
    require(isinstance(comments, list), "Native comments unavailable")
    seen = set()
    eligible = []
    revocations = []
    for comment in comments:
        require(
            isinstance(comment, dict) and _id(comment.get("id")) and comment["id"] not in seen,
            "Missing or duplicate native comment identity",
        )
        seen.add(comment["id"])
        body = comment.get("body")
        if not isinstance(body, str):
            continue
        if not _owner_comment(comment, enrollment, issue_number):
            if _owner(comment.get("user"), enrollment) and body.startswith((SCOPE_PREFIX, REVOKE_PREFIX)):
                raise ReceiptBlocked("Native owner marker metadata incomplete or app-mediated")
            continue
        if body.startswith(REVOKE_PREFIX):
            revocations.append(_document(body, REVOKE_PREFIX))
        elif body.startswith(SCOPE_PREFIX):
            record = _document(body, SCOPE_PREFIX)
            # A merge receipt never grants release; a separate purpose receipt
            # may coexist. Unknown/malformed owner scope records fail closed.
            require(
                set(record) == _SCOPE_FIELDS and record.get("purpose") in {"merge", "release"},
                "Malformed owner scope receipt",
            )
            if record["purpose"] == purpose:
                eligible.append((comment, record))
    require(len(eligible) == 1, "Missing or duplicate owner scope receipt for this purpose")
    comment, record = eligible[0]
    cid = comment["id"]
    if cid in revoked_ids:
        raise ReceiptRevoked(cid)
    for revoke in revocations:
        require(
            set(revoke) == {"receipt_comment_id", "receipt_sha256"}
            and _id(revoke.get("receipt_comment_id"))
            and _digest(revoke.get("receipt_sha256")),
            "Malformed owner revocation record",
        )
        # ID match is enough to block. A malformed or mistaken digest must not
        # make a clear owner's attempted revocation ineffective.
        if revoke["receipt_comment_id"] == cid:
            raise ReceiptRevoked(cid)
    created = _exact_timestamp(comment.get("created_at"))
    updated = _exact_timestamp(comment.get("updated_at"))
    require(created == updated and created <= now, "Owner receipt was edited or has invalid creation time")
    pin = Pin(cid, _hash(comment["body"]), created)
    require(
        pinned is None or (isinstance(pinned, Pin) and pinned == pin), "Pinned owner receipt changed or was replaced"
    )
    expires = _exact_timestamp(record["expires_at"])
    require(created < expires <= created + MAX_AGE and now < expires, "Owner scope expired or validity exceeds policy")
    require(
        record["repository"] == REPOSITORY
        and _id(record["repository_id"])
        and record["repository_id"] == enrollment.repository_id
        and _id(record["owner_id"])
        and record["owner_id"] == enrollment.owner_id
        and _id(record["issue_number"])
        and record["issue_number"] == issue_number
        and _id(record["issue_id"])
        and record["issue_id"] == issue["id"]
        and record["requirement_digest"] == requirement_digest
        and record["policy_sha"] == enrollment.policy_sha
        and record["base_sha"] == expected_base_sha,
        "Owner scope does not match enrolled owner, exact requirement, policy or base",
    )
    require(
        isinstance(record["allowed_paths"], list)
        and tuple(record["allowed_paths"]) == expected_paths
        and record["operations"] == ["modified"]
        and record["risk"] == "low",
        "Owner receipt operation, path or risk scope mismatch",
    )
    require(
        record["free_only"] is True
        and type(record["max_spend_usd_cents"]) is int
        and record["max_spend_usd_cents"] == 0
        and _id(record["max_attempts"])
        and record["max_attempts"] <= MAX_ATTEMPTS
        and _id(record["max_runtime_seconds"])
        and record["max_runtime_seconds"] <= MAX_RUNTIME_SECONDS,
        "Owner scope exceeds free-only bounded execution policy",
    )
    scope = OwnerScope(
        REPOSITORY, enrollment.owner_id, f"GH-{issue_number}", expected_paths, enrollment.policy_sha, created, expires
    )
    return Receipt(
        scope,
        requirement_digest,
        issue_number,
        issue["id"],
        enrollment.repository_id,
        expected_base_sha,
        purpose,
        record["max_attempts"],
        record["max_runtime_seconds"],
        pin,
        pinned is not None,
    )


def _native_get(endpoint: str) -> dict | list:
    try:
        result = subprocess.run(
            ["gh", "api", "--hostname", "github.com", "--method", "GET", endpoint],
            capture_output=True,
            check=False,
            timeout=30,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise ReceiptBlocked("Native GitHub verification unavailable") from exc
    require(
        result.returncode == 0 and len(result.stdout) <= MAX_RESPONSE_BYTES, "Native GitHub verification unavailable"
    )
    try:
        value = json.loads(result.stdout, object_pairs_hook=_unique_pairs)
    except (TypeError, ValueError) as exc:
        raise ReceiptBlocked("Invalid native GitHub response") from exc
    require(isinstance(value, (dict, list)), "Unexpected native GitHub response")
    return value


def live_verify(
    *,
    enrollment: Enrollment,
    issue_number: int,
    purpose: str,
    expected_base_sha: str,
    expected_paths: tuple[str, ...],
    now: datetime,
    pinned: Pin | None,
    revoked_ids: frozenset[int],
    get: NativeGet = _native_get,
) -> Receipt:
    """Read native owner, issue and complete comments, then re-read before return.

    This is a read-only interface. For actual effects, caller must require an
    already pinned receipt, protected revocation state, enforce time/retry
    accounting, run independent risk/CI/staging gates and reverify immediately
    before each effect. Native API reads are not transactional with GitHub or
    Vercel writes; do not claim atomic revocation from this function alone.
    """
    require(_id(issue_number), "Invalid requirement issue number")
    root = f"repos/{REPOSITORY}"
    meta = get(root)
    _repo(meta, enrollment)
    endpoint = f"{root}/issues/{issue_number}"
    issue = get(endpoint)
    require(
        isinstance(issue, dict)
        and type(issue.get("comments")) is int
        and 0 <= issue["comments"] < MAX_COMMENT_PAGES * 100,
        "Incomplete native issue comments metadata",
    )
    comments: list[dict] = []
    for page in range(1, MAX_COMMENT_PAGES + 1):
        batch = get(f"{endpoint}/comments?per_page=100&page={page}")
        require(isinstance(batch, list) and len(batch) <= 100, "Incomplete native comment page")
        comments.extend(batch)
        if len(batch) < 100:
            break
    else:
        raise ReceiptBlocked("Native comment pagination exhausted")
    require(len(comments) == issue["comments"], "Native comment count changed during verification")
    receipt = verify_records(
        enrollment=enrollment,
        issue=issue,
        comments=comments,
        issue_number=issue_number,
        purpose=purpose,
        expected_base_sha=expected_base_sha,
        expected_paths=expected_paths,
        now=now,
        pinned=pinned,
        revoked_ids=revoked_ids,
    )
    # Bind a complete current view and exact receipt bytes. Any edit/deletion
    # or unrelated concurrent issue mutation is conservatively a retry/block.
    latest_issue = get(endpoint)
    require(isinstance(latest_issue, dict) and latest_issue == issue, "Issue changed during native verification")
    latest_comment = get(f"{root}/issues/comments/{receipt.pin.comment_id}")
    matching = next(item for item in comments if item["id"] == receipt.pin.comment_id)
    require(
        isinstance(latest_comment, dict) and latest_comment == matching,
        "Owner receipt changed or disappeared during native verification",
    )
    _repo(get(root), enrollment)
    return receipt


def reverify_for_effect(
    *,
    enrollment: Enrollment,
    issue_number: int,
    purpose: str,
    expected_base_sha: str,
    expected_paths: tuple[str, ...],
    now: datetime,
    pinned: Pin,
    revoked_ids: frozenset[int],
    attempts_used: int,
    elapsed_runtime_seconds: int,
    spent_usd_cents: int,
    get: NativeGet = _native_get,
) -> Receipt:
    """Require the already persisted pin and protected counters for an effect.

    This returns evidence, not authorization or an effect. Call directly before
    each operation, and atomically reserve the corresponding attempt/runtime in
    the trusted orchestrator. Without durable state and a reservation mechanism,
    activation must remain off.
    """
    require(isinstance(pinned, Pin), "Effect requires an enrolled and persisted receipt pin")
    require(
        type(attempts_used) is int
        and attempts_used >= 0
        and type(elapsed_runtime_seconds) is int
        and elapsed_runtime_seconds >= 0
        and type(spent_usd_cents) is int
        and spent_usd_cents == 0,
        "Missing or invalid protected usage counters",
    )
    receipt = live_verify(
        enrollment=enrollment,
        issue_number=issue_number,
        purpose=purpose,
        expected_base_sha=expected_base_sha,
        expected_paths=expected_paths,
        now=now,
        pinned=pinned,
        revoked_ids=revoked_ids,
        get=get,
    )
    require(
        receipt.pinned_for_effect
        and attempts_used < receipt.max_attempts
        and elapsed_runtime_seconds < receipt.max_runtime_seconds,
        "Owner scope retry or runtime limit exhausted",
    )
    return receipt
