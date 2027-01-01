"""Inactive owner-only development intake controller.

The protected caller injects authenticated, complete GitHub reads and its own
clock/base pin. Never bind this interface to public request JSON. No live
transport, durable development store, worker, or effect is configured here.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Literal, Protocol

from autonomous.owner_receipts import OWNER_ID, OWNER_LOGIN, REPOSITORY_ID
from delivery.external_consumer import validate_consumer_preflight
from delivery.github_app import REPOSITORY
from delivery.intake import valid_sha

_ROOT = f"repos/{REPOSITORY}"
_MAIN = f"{_ROOT}/git/ref/heads/main"
_MAX_RESPONSE = 8_000_000
_MAX_ARCHIVE = 128_000
_MAX_BRANCH_PAGES = 20


class NativeReadTransport(Protocol):
    """Trusted, authenticated, repo-fixed transport; enforce byte/time limits
    before parsing, reject unsafe redirects, duplicate JSON and partial pages.

    The archive endpoint must use the exact artifact ID and not an input URL.
    A fixture implementing this protocol does not establish native provenance.
    """

    def get(self, endpoint: str, *, max_bytes: int) -> dict | list: ...
    def download_archive(self, artifact_id: int, *, max_bytes: int) -> bytes: ...


@dataclass(frozen=True)
class DevelopmentClaimRequest:
    """Verified-input request, not a claim or credential.

    The eventual protected store must independently authenticate the exact
    native source and current owner approval, never trust this dataclass
    merely because a caller can construct it.
    """

    repository_id: int
    owner_id: int
    issue_id: int
    issue_number: int
    run_id: int
    artifact_id: int
    artifact_digest: str
    base_sha: str
    packet_digest: str
    requirement_digest: str
    approved_paths: tuple[str, ...]
    dispatch_created_at: datetime
    verified_at: datetime
    task_branches: tuple[str, ...]
    operation: Literal["development"] = field(default="development", init=False)


@dataclass(frozen=True)
class DevelopmentReservation:
    request: DevelopmentClaimRequest
    lease_token: str
    expires_at: datetime


@dataclass(frozen=True)
class DevelopmentTerminalProof:
    """Authenticated terminal observer output, never a worker assertion."""

    lease_token: str
    packet_digest: str
    native_event_ref: str
    proof_sha256: str
    observed_at: datetime
    outcome: Literal["APPLIED", "NOT_APPLIED"]
    no_future_dispatch: bool


class DevelopmentReservationStore(Protocol):
    """Separate, unimplemented development operation contract.

    Reserve atomically and exclusively across packets, bases, issue IDs and
    overlapping branches; persist a one-use packet/requirement claim before
    effects. Re-fetch native approval at claim and persist revocations even
    if markers disappear. No dispatch after expiry/revocation. A crash after
    claim is ambiguous, not retry authority; only authenticated proof can
    reconcile and never trust a worker's own terminal report. A merge/release
    receipt or lease is not valid for this operation.
    """

    def reserve(self, request: DevelopmentClaimRequest, now: datetime) -> DevelopmentReservation: ...
    def revoke(self, request: DevelopmentClaimRequest, now: datetime) -> None: ...
    def claim(self, reservation: DevelopmentReservation, now: datetime) -> None: ...
    def mark_ambiguous(self, reservation: DevelopmentReservation, now: datetime) -> None: ...
    def reconcile(self, reservation: DevelopmentReservation, now: datetime) -> DevelopmentTerminalProof: ...


@dataclass(frozen=True)
class DevelopmentPreparation:
    blocker: str
    request: DevelopmentClaimRequest | None = None
    ready_for_execution: bool = field(default=False, init=False)
    publication_authorized: bool = field(default=False, init=False)
    release_authorized: bool = field(default=False, init=False)


def _check(condition: bool) -> None:
    if not condition:
        raise ValueError("Unverified development evidence")


def _id(value: object) -> bool:
    return type(value) is int and value > 0


def _owner(value: dict) -> bool:
    return (
        isinstance(value, dict)
        and _id(value.get("id"))
        and value["id"] == OWNER_ID
        and value.get("login") == OWNER_LOGIN
        and value.get("type") == "User"
    )


def _repository(meta: dict) -> bool:
    return (
        _id(meta.get("id"))
        and meta["id"] == REPOSITORY_ID
        and meta.get("full_name") == REPOSITORY
        and _owner(meta.get("owner"))
        and meta.get("default_branch") == "main"
        and meta.get("archived") is False
    )


def _complete_page(native: NativeReadTransport, endpoint: str, field: str, maximum: int) -> dict:
    payload = native.get(f"{endpoint}?per_page=100&page=1", max_bytes=_MAX_RESPONSE)
    values = payload[field]
    count = payload["total_count"]
    _check(type(count) is int and 0 < count <= maximum and isinstance(values, list) and len(values) == count)
    ids = [item["id"] for item in values]
    _check(all(_id(item) for item in ids) and len(set(ids)) == count)
    return payload


def _branches(native: NativeReadTransport) -> tuple[str, ...]:
    names: set[str] = set()
    for page in range(1, _MAX_BRANCH_PAGES + 1):
        batch = native.get(f"{_ROOT}/branches?per_page=100&page={page}", max_bytes=_MAX_RESPONSE)
        _check(isinstance(batch, list) and len(batch) <= 100)
        for item in batch:
            name = item["name"]
            _check(isinstance(name, str) and 0 < len(name) <= 1024 and name not in names)
            names.add(name)
        if len(batch) < 100:
            _check("main" in names)
            return tuple(sorted(names))
    raise ValueError("Incomplete native branch inventory")


def prepare_development(
    *,
    native: NativeReadTransport,
    run_id: int,
    issue_number: int,
    trusted_base: str,
    now: datetime,
) -> DevelopmentPreparation:
    """Read the exact native owner-dispatched work packet before any claim.

    A successful read produces only a bounded claim request; no reservation
    is available or invoked. Main/owner/issue/run metadata are re-read to
    catch drift; GitHub and protected storage cannot be made atomic by reads.
    Eventual effects require a separately authenticated protected controller
    re-reading this evidence, one-use ledger, and independent semantic review.
    """
    try:
        _check(_id(run_id) and _id(issue_number) and valid_sha(trusted_base))
        _check(isinstance(now, datetime) and now.tzinfo is not None and now.utcoffset() is not None)
        meta = native.get(_ROOT, max_bytes=_MAX_RESPONSE)
        _check(_repository(meta))
        main = native.get(_MAIN, max_bytes=_MAX_RESPONSE)
        _check(
            main["ref"] == "refs/heads/main"
            and main["object"]["type"] == "commit"
            and main["object"]["sha"] == trusted_base
        )
        run_path = f"{_ROOT}/actions/runs/{run_id}"
        issue_path = f"{_ROOT}/issues/{issue_number}"
        run = native.get(run_path, max_bytes=_MAX_RESPONSE)
        _check(run["id"] == run_id and _owner(run["actor"]) and _owner(run["triggering_actor"]))
        issue = native.get(issue_path, max_bytes=_MAX_RESPONSE)
        _check(
            issue["number"] == issue_number
            and _owner(issue["user"])
            and "performed_via_github_app" in issue
            and issue["performed_via_github_app"] is None
        )
        jobs = _complete_page(native, f"{run_path}/attempts/1/jobs", "jobs", 50)
        artifacts = _complete_page(native, f"{run_path}/artifacts", "artifacts", 100)
        matches = [item for item in artifacts["artifacts"] if item["name"] == "requirement-delivery-task"]
        _check(len(matches) == 1 and matches[0]["expired"] is False)
        artifact = matches[0]
        size = artifact["size_in_bytes"]
        _check(type(size) is int and 0 < size <= _MAX_ARCHIVE)
        archive = native.download_archive(artifact["id"], max_bytes=_MAX_ARCHIVE)
        result = validate_consumer_preflight(
            current_main=trusted_base,
            run=run,
            jobs=jobs["jobs"],
            artifacts=artifacts["artifacts"],
            archive_bytes=archive,
            issue=issue,
            now=now,
            existing_branches=_branches(native),
            # Never pretend this is a durable replay inventory. The result
            # remains inactive and MUST NOT be passed directly to a worker.
            observed_packet_digests=(),
        )
        _check(
            result.packet_verified
            and result.packet_digest is not None
            and result.requirement_digest is not None
            and bool(result.approved_paths)
        )
        if result.blocker == "branch_collision_reconcile":
            return DevelopmentPreparation(result.blocker)
        _check(result.blocker == "protected_claim_not_wired")
        for endpoint, previous in (
            (_ROOT, meta),
            (issue_path, issue),
            (run_path, run),
            (_MAIN, main),
        ):
            _check(native.get(endpoint, max_bytes=_MAX_RESPONSE) == previous)
        _check(
            _complete_page(native, f"{run_path}/artifacts", "artifacts", 100) == artifacts
            and _complete_page(native, f"{run_path}/attempts/1/jobs", "jobs", 50) == jobs
            and not set(result.task_branches).intersection(_branches(native))
        )
        request = DevelopmentClaimRequest(
            REPOSITORY_ID,
            OWNER_ID,
            issue["id"],
            issue_number,
            run_id,
            artifact["id"],
            artifact["digest"],
            trusted_base,
            result.packet_digest,
            result.requirement_digest,
            result.approved_paths,
            datetime.fromisoformat(run["created_at"][:-1] + "+00:00"),
            now.astimezone(UTC),
            result.task_branches,
        )
        return DevelopmentPreparation("protected_development_claim_unconfigured", request)
    except Exception:  # noqa: BLE001 - fail closed at the injected transport boundary
        # The injected transport can raise arbitrary provider exceptions.
        # Failure is closed and no raw issue text, endpoint, or token is logged.
        return DevelopmentPreparation("native_development_evidence_unverified")
