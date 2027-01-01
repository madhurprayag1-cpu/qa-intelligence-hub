from dataclasses import asdict
from datetime import UTC, datetime
import hashlib
import io
import json
from zipfile import ZIP_DEFLATED, ZipFile

import pytest

from autonomous.owner_receipts import OWNER_ID, OWNER_LOGIN, REPOSITORY_ID
from delivery.domain_router import lock_routing, suggest_domains
from delivery.external_consumer import validate_consumer_preflight
from delivery.external_task import external_task_packet
from delivery.github_app import REPOSITORY
from delivery.intake import parse_issue

BASE = "a" * 40
NOW = datetime(2026, 12, 31, 12, 30, tzinfo=UTC)
PATHS = ["frontend/src/AirlineView.tsx"]
PROBLEM = "Show airport information"
OWNER = {"login": OWNER_LOGIN, "id": OWNER_ID}
REPO = {"full_name": REPOSITORY, "id": REPOSITORY_ID}
ISSUE = {
    "number": 123,
    "repository_url": f"https://api.github.com/repos/{REPOSITORY}",
    "url": f"https://api.github.com/repos/{REPOSITORY}/issues/123",
    "id": 456,
    "state": "open",
    "author_association": "OWNER",
    "user": OWNER,
    "updated_at": "2026-12-31T11:59:00Z",
    "body": f"### Problem statement\n{PROBLEM}\n### Proposed behavior\nShow notice\n"
    "### Testable acceptance criteria\n- Notice shown\n### Risks and dependencies\nNone",
}


def bundle(packet):
    buf = io.BytesIO()
    with ZipFile(buf, "w") as archive:
        archive.writestr("requirement-delivery-task.json", json.dumps(packet))
    return buf.getvalue()


def fixture():
    route = json.loads(
        json.dumps(
            asdict(
                lock_routing(
                    PROBLEM,
                    suggest_domains(PROBLEM).digest,
                    primary_domain="airline",
                    override=True,
                )
            )
        )
    )
    req = parse_issue(
        {"repository": REPO, "sender": OWNER, "issue": ISSUE},
        repository=REPOSITORY,
        trusted_owner=OWNER_LOGIN,
        base_sha=BASE,
        approved_paths=PATHS,
        routing_receipt=route,
        external_scope=True,
    )
    packet = external_task_packet(req, req.digest)
    data = bundle(packet)
    run = {
        "id": 10,
        "run_attempt": 1,
        "event": "workflow_dispatch",
        "status": "completed",
        "conclusion": "success",
        "head_sha": BASE,
        "head_branch": "main",
        "path": ".github/workflows/requirement-delivery.yml",
        "repository": REPO,
        "head_repository": REPO,
        "actor": OWNER,
        "triggering_actor": OWNER,
        "created_at": "2026-12-31T12:00:00Z",
        "updated_at": "2026-12-31T12:05:00Z",
    }
    job = {
        "id": 20,
        "run_id": 10,
        "run_attempt": 1,
        "name": "Dry-run owner requirement plan",
        "head_sha": BASE,
        "status": "completed",
        "conclusion": "success",
        "steps": [
            {"name": name, "status": "completed", "conclusion": "success"}
            for name in (
                "Verify owner and immutable base",
                "Verify checked-out tree",
                "Read trusted issue and run offline planner",
                "Upload safe dry-run plan evidence",
                "Upload scoped external worker packet",
            )
        ],
    }
    artifact = {
        "id": 30,
        "name": "requirement-delivery-task",
        "expired": False,
        "digest": "sha256:" + hashlib.sha256(data).hexdigest(),
        "size_in_bytes": len(data),
        "workflow_run": {
            "id": 10,
            "repository_id": REPOSITORY_ID,
            "head_repository_id": REPOSITORY_ID,
            "head_branch": "main",
            "head_sha": BASE,
        },
    }
    return dict(
        current_main=BASE,
        run=run,
        jobs=[job],
        artifacts=[artifact],
        archive_bytes=data,
        issue=dict(ISSUE),
        now=NOW,
        existing_branches=(),
        observed_packet_digests=(),
    )


def test_valid_native_reference_never_grants_authority():
    result = validate_consumer_preflight(**fixture())
    assert result.packet_verified
    assert not result.ready_for_execution and not result.publication_authorized
    assert not result.release_authorized
    assert result.blocker == "protected_claim_not_wired"
    assert len(result.task_branches) == 1


@pytest.mark.parametrize(
    "field,value",
    [
        ("event", "push"),
        ("run_attempt", 2),
        ("head_sha", "b" * 40),
        ("actor", {"login": OWNER_LOGIN, "id": 9}),
        ("triggering_actor", {}),
        ("conclusion", "failure"),
        ("created_at", "2026-12-30T12:00:00Z"),
        ("path", ".github/workflows/other.yml"),
        ("head_repository", {"id": 1}),
    ],
)
def test_wrong_native_provenance(field, value):
    args = fixture()
    args["run"][field] = value
    assert not validate_consumer_preflight(**args).packet_verified


@pytest.mark.parametrize(
    "change", ["artifact_missing", "artifact_duplicate", "digest", "zip", "job", "issue", "edited"]
)
def test_missing_forged_or_changed_evidence(change):
    args = fixture()
    if change == "artifact_missing":
        args["artifacts"] = []
    elif change == "artifact_duplicate":
        args["artifacts"] *= 2
    elif change == "digest":
        args["artifacts"][0]["digest"] = "sha256:" + "0" * 64
    elif change == "zip":
        args["archive_bytes"] = b"bad"
    elif change == "job":
        args["jobs"][0]["steps"].pop()
    elif change == "issue":
        args["issue"]["user"] = {"login": OWNER_LOGIN, "id": 99}
    else:
        args["issue"]["body"] += " altered"
    result = validate_consumer_preflight(**args)
    assert not result.packet_verified and not result.ready_for_execution


def test_collision_and_replay_remain_blocked():
    args = fixture()
    valid = validate_consumer_preflight(**args)
    args["existing_branches"] = valid.task_branches
    assert validate_consumer_preflight(**args).blocker == "branch_collision_reconcile"
    args["existing_branches"] = ()
    args["observed_packet_digests"] = (valid.packet_digest,)
    assert validate_consumer_preflight(**args).blocker == "packet_replay_reconcile"


def test_forged_packet_with_matching_archive_digest_rejected():
    args = fixture()
    with ZipFile(io.BytesIO(args["archive_bytes"])) as archive:
        packet = json.loads(archive.read("requirement-delivery-task.json"))
    packet["tasks"][0]["branch"] = "agent/foreign/delivery-123"
    data = bundle(packet)
    args["archive_bytes"] = data
    args["artifacts"][0]["size_in_bytes"] = len(data)
    args["artifacts"][0]["digest"] = "sha256:" + hashlib.sha256(data).hexdigest()
    assert not validate_consumer_preflight(**args).packet_verified


def test_duplicate_json_and_wrong_zip_member_rejected():
    for name, contents in (
        ("requirement-delivery-task.json", '{"version":"x","version":"y"}'),
        ("../requirement-delivery-task.json", "{}"),
    ):
        args = fixture()
        buf = io.BytesIO()
        with ZipFile(buf, "w") as archive:
            archive.writestr(name, contents)
        data = buf.getvalue()
        args["archive_bytes"] = data
        args["artifacts"][0]["size_in_bytes"] = len(data)
        args["artifacts"][0]["digest"] = "sha256:" + hashlib.sha256(data).hexdigest()
        assert not validate_consumer_preflight(**args).packet_verified


@pytest.mark.parametrize(
    "field,value",
    [
        ("repository_url", None),
        ("repository_url", "https://api.github.com/repos/other/qa-intelligence-hub"),
        ("url", None),
        ("url", f"https://api.github.com/repos/{REPOSITORY}/issues/124"),
        ("url", "https://api.github.com/repos/other/qa-intelligence-hub/issues/123"),
    ],
)
def test_missing_or_foreign_issue_repository_identity_rejected(field, value):
    args = fixture()
    if value is None:
        args["issue"].pop(field)
    else:
        args["issue"][field] = value
    result = validate_consumer_preflight(**args)
    assert not result.packet_verified
    assert result.blocker == "native_evidence_unverified"


def test_corrupt_deflate_with_matching_archive_digest_fails_closed():
    args = fixture()
    name = "requirement-delivery-task.json"
    buf = io.BytesIO()
    with ZipFile(buf, "w", compression=ZIP_DEFLATED) as archive:
        archive.writestr(name, '{"version":"external-task-v1"}')
    data = bytearray(buf.getvalue())
    offset = 30 + len(name.encode())
    # Reserved DEFLATE block type forces actual decompression failure.
    data[offset] = 7
    args["archive_bytes"] = bytes(data)
    args["artifacts"][0]["size_in_bytes"] = len(data)
    args["artifacts"][0]["digest"] = "sha256:" + hashlib.sha256(data).hexdigest()
    result = validate_consumer_preflight(**args)
    assert not result.packet_verified
    assert result.blocker == "native_evidence_unverified"
