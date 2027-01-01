"""Inactive read-only external worker preflight.

Inputs must be independently fetched native GitHub API records, not user
provided JSON. This pure reference does not perform those authenticated
reads or a durable claim; it can never authorize a branch, worker or release.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
import hashlib
import io
import json
from zipfile import BadZipFile, ZIP_DEFLATED, ZIP_STORED, ZipFile
import zlib

from autonomous.owner_receipts import OWNER_ID, OWNER_LOGIN, REPOSITORY_ID
from delivery.external_task import verify_external_task_packet
from delivery.github_app import REPOSITORY
from delivery.intake import parse_issue, valid_sha

_WORKFLOW = ".github/workflows/requirement-delivery.yml"
_JOB = "Dry-run owner requirement plan"
_STEPS = {
    "Verify owner and immutable base",
    "Verify checked-out tree",
    "Read trusted issue and run offline planner",
    "Upload safe dry-run plan evidence",
    "Upload scoped external worker packet",
}
_ARTIFACT = "requirement-delivery-task"
_REPO_API = f"https://api.github.com/repos/{REPOSITORY}"
_MEMBER = "requirement-delivery-task.json"
_MAX_ARCHIVE = 128_000
_MAX_PACKET = 64_000
_MAX_AGE = timedelta(hours=1)


@dataclass(frozen=True)
class Preflight:
    packet_verified: bool
    blocker: str
    packet_digest: str | None = None
    task_branches: tuple[str, ...] = ()
    # Intentional invariant, including on a conformant packet: no protected
    # one-use reservation or independently authenticated producer is wired.
    ready_for_execution: bool = False
    publication_authorized: bool = False
    release_authorized: bool = False
    requirement_digest: str | None = None
    approved_paths: tuple[str, ...] = ()


def _require(condition: bool) -> None:
    if not condition:
        raise ValueError("Unverified task evidence")


def _id(value: object) -> bool:
    return type(value) is int and value > 0


def _owner(value: object) -> bool:
    return (
        isinstance(value, dict)
        and value.get("login") == OWNER_LOGIN
        and type(value.get("id")) is int
        and value["id"] == OWNER_ID
    )


def _repo(value: object) -> bool:
    return (
        isinstance(value, dict)
        and value.get("full_name") == REPOSITORY
        and type(value.get("id")) is int
        and value["id"] == REPOSITORY_ID
    )


def _timestamp(value: str) -> datetime:
    _require(isinstance(value, str) and value.endswith("Z"))
    return datetime.fromisoformat(value[:-1] + "+00:00")


def _unique(pairs: list[tuple]) -> dict:
    result = {}
    for key, value in pairs:
        _require(key not in result)
        result[key] = value
    return result


def validate_consumer_preflight(
    *,
    current_main: str,
    run: dict,
    jobs: list,
    artifacts: list,
    archive_bytes: bytes,
    issue: dict,
    now: datetime,
    existing_branches: tuple[str, ...],
    observed_packet_digests: tuple[str, ...],
) -> Preflight:
    """Validate bounded native records and recompute an immutable task packet.

    A positive packet result is diagnostic only. The caller MUST independently
    establish native read provenance (full run, all jobs and all artifacts,
    current main, fresh issue, complete ref inventory) before using this
    reference. No API access or claim store is supplied by this function.
    """
    try:
        _require(isinstance(now, datetime) and now.tzinfo is not None and valid_sha(current_main))
        now = now.astimezone(UTC)
        created, finished = _timestamp(run["created_at"]), _timestamp(run["updated_at"])
        _require(
            _id(run["id"])
            and type(run["run_attempt"]) is int
            and run["run_attempt"] == 1
            and run["event"] == "workflow_dispatch"
            and run["status"] == "completed"
            and run["conclusion"] == "success"
            and run["head_sha"] == current_main
            and run["head_branch"] == "main"
            and run["path"] == _WORKFLOW
            and _repo(run["repository"])
            and _repo(run["head_repository"])
            and _owner(run["actor"])
            and _owner(run["triggering_actor"])
            and now - _MAX_AGE <= created <= finished <= now
        )
        _require(isinstance(jobs, list) and 1 <= len(jobs) <= 50)
        # The native workflow may include skipped non-applicable jobs, but
        # exactly one completed successful named plan job is mandatory.
        plans = [j for j in jobs if j["name"] == _JOB]
        _require(len(plans) == 1)
        job = plans[0]
        _require(
            _id(job["id"])
            and type(job["run_id"]) is int
            and job["run_id"] == run["id"]
            and type(job["run_attempt"]) is int
            and job["run_attempt"] == 1
            and job["head_sha"] == current_main
            and job["status"] == "completed"
            and job["conclusion"] == "success"
            and isinstance(job["steps"], list)
            and 1 <= len(job["steps"]) <= 100
        )
        for name in _STEPS:
            matches = [s for s in job["steps"] if s["name"] == name]
            _require(
                len(matches) == 1 and matches[0]["status"] == "completed" and matches[0]["conclusion"] == "success"
            )
        _require(isinstance(artifacts, list) and 1 <= len(artifacts) <= 100)
        matches = [a for a in artifacts if a["name"] == _ARTIFACT]
        _require(len(matches) == 1)
        artifact = matches[0]
        parent = artifact["workflow_run"]
        _require(
            _id(artifact["id"])
            and artifact["expired"] is False
            and type(archive_bytes) is bytes
            and 0 < len(archive_bytes) <= _MAX_ARCHIVE
            and type(artifact["size_in_bytes"]) is int
            and artifact["size_in_bytes"] == len(archive_bytes)
            and artifact["digest"] == "sha256:" + hashlib.sha256(archive_bytes).hexdigest()
            and type(parent["id"]) is int
            and parent["id"] == run["id"]
            and type(parent["repository_id"]) is int
            and parent["repository_id"] == REPOSITORY_ID
            and type(parent["head_repository_id"]) is int
            and parent["head_repository_id"] == REPOSITORY_ID
            and parent["head_branch"] == "main"
            and parent["head_sha"] == current_main
        )
        with ZipFile(io.BytesIO(archive_bytes)) as archive:
            files = archive.infolist()
            _require(
                len(files) == 1
                and files[0].filename == _MEMBER
                and files[0].compress_type in {ZIP_STORED, ZIP_DEFLATED}
                and 0 < files[0].file_size <= _MAX_PACKET
            )
            with archive.open(files[0]) as member:
                data = member.read(_MAX_PACKET + 1)
            _require(len(data) == files[0].file_size)
        packet = json.loads(data.decode("utf-8"), object_pairs_hook=_unique)
        _require(
            _id(issue["id"])
            and _id(issue["number"])
            and issue["number"] == packet["issue_number"]
            and issue["repository_url"] == _REPO_API
            and issue["url"] == f"{_REPO_API}/issues/{issue['number']}"
            and issue["state"] == "open"
            and "pull_request" not in issue
            and issue["author_association"] == "OWNER"
            and _owner(issue["user"])
            and _timestamp(issue["updated_at"]) <= created
        )
        requirement = parse_issue(
            {"repository": run["repository"], "sender": run["actor"], "issue": issue},
            repository=REPOSITORY,
            trusted_owner=OWNER_LOGIN,
            base_sha=current_main,
            approved_paths=packet["approved_paths"],
            routing_receipt=packet["routing_decision"],
            external_scope=True,
        )
        _require(verify_external_task_packet(requirement, packet["requirement_digest"], packet))
        branches = tuple(t["branch"] for t in packet["tasks"])
        digest = packet["packet_digest"]
        _require(
            isinstance(existing_branches, tuple)
            and all(isinstance(b, str) for b in existing_branches)
            and isinstance(observed_packet_digests, tuple)
            and all(isinstance(d, str) for d in observed_packet_digests)
        )
        blocker = "protected_claim_not_wired"
        if digest in observed_packet_digests:
            blocker = "packet_replay_reconcile"
        elif set(branches).intersection(existing_branches):
            blocker = "branch_collision_reconcile"
        return Preflight(
            True,
            blocker,
            digest,
            branches,
            requirement_digest=requirement.digest,
            approved_paths=requirement.approved_paths,
        )
    except (
        KeyError,
        ValueError,
        TypeError,
        AttributeError,
        OverflowError,
        RuntimeError,
        RecursionError,
        NotImplementedError,
        BadZipFile,
        zlib.error,
        EOFError,
        OSError,
    ):
        return Preflight(False, "native_evidence_unverified")
