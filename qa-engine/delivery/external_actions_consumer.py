"""Native owner-only external task evidence reader; no execution authority."""

from __future__ import annotations

from datetime import UTC, datetime
import json
import os
from pathlib import Path
import re

from autonomous.owner_receipts import OWNER_ID, OWNER_LOGIN, REPOSITORY_ID
from delivery.external_actions_transport import ActionsReadTransport, verify_controller_run
from delivery.external_consumer_native import NativeReadTransport, prepare_development
from delivery.github_app import REPOSITORY
from delivery.intake import valid_sha

_ROOT = f"repos/{REPOSITORY}"
_DIGEST = re.compile(r"[a-f0-9]{64}")


def verify_external_task(
    *,
    native: NativeReadTransport,
    controller_run_id: int,
    source_run_id: int,
    issue_number: int,
    trusted_base: str,
    approved_requirement_digest: str,
    approved_packet_digest: str,
    now: datetime,
) -> dict:
    for value in (controller_run_id, source_run_id, issue_number):
        if type(value) is not int or value <= 0:
            raise ValueError("Invalid native run or issue")
    if controller_run_id == source_run_id or not valid_sha(trusted_base):
        raise ValueError("Invalid controller source")
    if not _DIGEST.fullmatch(approved_requirement_digest) or not _DIGEST.fullmatch(approved_packet_digest):
        raise ValueError("Exact owner requirement and packet digests required")
    controller_path = f"{_ROOT}/actions/runs/{controller_run_id}"
    if not verify_controller_run(
        native.get(controller_path, max_bytes=8_000_000),
        run_id=controller_run_id,
        trusted_base=trusted_base,
        now=now,
    ):
        raise ValueError("Native controller owner dispatch unverified")
    request = prepare_development(
        native=native, run_id=source_run_id, issue_number=issue_number, trusted_base=trusted_base, now=now
    ).request
    if (
        request is None
        or request.requirement_digest != approved_requirement_digest
        or request.packet_digest != approved_packet_digest
        or not verify_controller_run(
            native.get(controller_path, max_bytes=8_000_000),
            run_id=controller_run_id,
            trusted_base=trusted_base,
            now=now,
        )
    ):
        raise ValueError("Exact source task or controller drift")
    return {
        "schema": "external-task-native-read-v1",
        "repository_id": REPOSITORY_ID,
        "owner_id": OWNER_ID,
        "controller_run_id": controller_run_id,
        "source_run_id": source_run_id,
        "source_attempt": 1,
        "issue_number": issue_number,
        "issue_id": request.issue_id,
        "artifact_id": request.artifact_id,
        "artifact_digest": request.artifact_digest,
        "base_sha": trusted_base,
        "requirement_digest": request.requirement_digest,
        "packet_digest": request.packet_digest,
        "approved_path_count": len(request.approved_paths),
        "verified_at": now.astimezone(UTC).isoformat(),
        "source_preflight_verified": True,
        "ready_for_execution": False,
        "publication_authorized": False,
        "release_authorized": False,
    }


def _positive_integer(name: str) -> int:
    value = os.environ[name]
    if not re.fullmatch(r"[1-9][0-9]{0,19}", value):
        raise ValueError("Invalid owner-dispatch value")
    return int(value)


def main() -> int:
    """Runner-only entrypoint. No user-supplied transport, path or URL."""
    try:
        base = os.environ["GITHUB_SHA"]
        if (
            os.environ.get("GITHUB_ACTIONS") != "true"
            or os.environ.get("RUNNER_ENVIRONMENT") != "github-hosted"
            or os.environ.get("GITHUB_REPOSITORY") != REPOSITORY
            or os.environ.get("GITHUB_REPOSITORY_ID") != str(REPOSITORY_ID)
            or os.environ.get("GITHUB_ACTOR") != OWNER_LOGIN
            or os.environ.get("GITHUB_ACTOR_ID") != str(OWNER_ID)
            or os.environ.get("GITHUB_TRIGGERING_ACTOR") != OWNER_LOGIN
            or os.environ.get("GITHUB_EVENT_NAME") != "workflow_dispatch"
            or os.environ.get("GITHUB_REF") != "refs/heads/main"
            or os.environ.get("GITHUB_RUN_ATTEMPT") != "1"
            or os.environ.get("GITHUB_WORKFLOW_REF")
            != f"{REPOSITORY}/.github/workflows/external-task-verify.yml@refs/heads/main"
            or os.environ.get("GITHUB_WORKFLOW_SHA") != base
            or os.environ.get("APPROVED_BASE_SHA") != base
            or not valid_sha(base)
        ):
            raise ValueError("Invalid owner controller environment")
        receipt = verify_external_task(
            native=ActionsReadTransport(os.environ["GH_TOKEN"]),
            controller_run_id=_positive_integer("GITHUB_RUN_ID"),
            source_run_id=_positive_integer("SOURCE_RUN_ID"),
            issue_number=_positive_integer("ISSUE_NUMBER"),
            trusted_base=base,
            approved_requirement_digest=os.environ["APPROVED_REQUIREMENT_DIGEST"],
            approved_packet_digest=os.environ["APPROVED_PACKET_DIGEST"],
            now=datetime.now(UTC),
        )
        output = Path(os.environ["RUNNER_TEMP"]) / "external-task-native-read.json"
        with output.open("x", encoding="utf-8") as handle:
            json.dump(receipt, handle, indent=2, sort_keys=True)
            handle.write("\n")
        print("Native task input verified; no execution, publication or release authority.")
        return 0
    except (OSError, KeyError, TypeError, ValueError, OverflowError):
        print("Native task input unverified; no execution, publication or release authority.")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
