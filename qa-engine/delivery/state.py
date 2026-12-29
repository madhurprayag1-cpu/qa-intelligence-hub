"""Immutable run-state transitions; caller persists artifacts outside the repo."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Iterable
from dataclasses import dataclass

from delivery.intake import valid_sha

_DIGEST = re.compile(r"[a-f0-9]{64}")
_STAGES = ("INTAKE", "PLANNED", "PATCHED", "TESTED", "REVIEWED", "DRAFTED")


def valid_digest(value: str) -> bool:
    return isinstance(value, str) and bool(_DIGEST.fullmatch(value))


@dataclass(frozen=True)
class DeliveryState:
    requirement_digest: str
    stage: str
    completed: tuple[tuple[str, str], ...]

    def to_dict(self) -> dict:
        return {
            "requirement_digest": self.requirement_digest,
            "stage": self.stage,
            "completed": [list(entry) for entry in self.completed],
        }

    @classmethod
    def from_dict(cls, data: dict) -> DeliveryState:
        """Parse structural state only; no authenticity or replay authority is implied."""
        try:
            state = initial_state(data["requirement_digest"])
            for step, digest in data["completed"]:
                state = advance(state, step, digest)
            if state.stage != data["stage"]:
                raise ValueError("Inconsistent state stage")
        except (KeyError, TypeError) as exc:
            raise ValueError("Invalid saved state") from exc
        return state


def initial_state(requirement_digest: str) -> DeliveryState:
    if not valid_digest(requirement_digest):
        raise ValueError("Invalid requirement digest")
    return DeliveryState(requirement_digest, "INTAKE", ())


def advance(state: DeliveryState, stage: str, artifact_digest: str) -> DeliveryState:
    if state.stage in ("BLOCKED", "DRAFTED") or state.stage not in _STAGES:
        raise ValueError("Run is terminal or invalid")
    if not valid_digest(artifact_digest):
        raise ValueError("Missing artifact digest")
    expected = _STAGES[_STAGES.index(state.stage) + 1]
    if stage not in (expected, "BLOCKED"):
        raise ValueError("Unexpected or repeated state transition")
    return DeliveryState(state.requirement_digest, stage, state.completed + ((stage, artifact_digest),))


@dataclass(frozen=True)
class TrustedArtifact:
    """Record retrieved by the caller from an independently authenticated store.

    This data class is not itself proof that the source was authenticated.
    """

    stage: str
    requirement_digest: str
    base_sha: str
    candidate_sha: str | None
    source_id: str
    content: bytes


@dataclass(frozen=True)
class VerifiedResume:
    """Verified history only. Mutating replay still requires external reconciliation."""

    state: DeliveryState
    base_sha: str
    candidate_sha: str | None
    source_id: str
    replay_authorized: bool = False


def verify_resume(
    saved: dict,
    *,
    expected_requirement_digest: str,
    expected_base_sha: str,
    expected_candidate_sha: str | None,
    trusted_source_id: str,
    artifacts: Iterable[TrustedArtifact],
) -> VerifiedResume:
    """Verify persisted stage bytes and context against trusted external inputs.

    The caller must authenticate the store/source and derive the expected
    requirement digest and revisions independently of the saved state. A
    matching identifier or digest alone does not authenticate either source.
    No stage is rerun, nor are any Git, provider or deployment actions granted.
    """
    if (
        not valid_digest(expected_requirement_digest)
        or not valid_sha(expected_base_sha)
        or not isinstance(trusted_source_id, str)
        or not re.fullmatch(r"[A-Za-z0-9_.:/-]{1,160}", trusted_source_id)
    ):
        raise ValueError("Missing trusted resume context")
    state = DeliveryState.from_dict(saved)
    if state.requirement_digest != expected_requirement_digest:
        raise ValueError("Saved requirement differs from approved requirement")
    candidate_stages = {"TESTED", "REVIEWED", "DRAFTED"}
    reached_candidate = any(stage in candidate_stages for stage, _ in state.completed)
    if reached_candidate and (not valid_sha(expected_candidate_sha) or expected_candidate_sha == expected_base_sha):
        raise ValueError("Missing distinct trusted candidate revision")
    if not reached_candidate and expected_candidate_sha is not None:
        raise ValueError("Unexpected candidate identity for untested state")
    records = tuple(artifacts)
    if len(records) != len(state.completed) or any(not isinstance(record, TrustedArtifact) for record in records):
        raise ValueError("Artifact history is missing or invalid")
    by_stage = {record.stage: record for record in records}
    if len(by_stage) != len(records) or set(by_stage) != {stage for stage, _ in state.completed}:
        raise ValueError("Artifact stages are missing, duplicated or unexpected")
    for stage, digest in state.completed:
        record = by_stage[stage]
        expected_candidate = (
            expected_candidate_sha if stage in candidate_stages or (stage == "BLOCKED" and reached_candidate) else None
        )
        if (
            record.requirement_digest != expected_requirement_digest
            or record.base_sha != expected_base_sha
            or record.candidate_sha != expected_candidate
            or record.source_id != trusted_source_id
            or not isinstance(record.content, bytes)
            or not 0 < len(record.content) <= 20_000_000
            or hashlib.sha256(record.content).hexdigest() != digest
        ):
            raise ValueError("Artifact context or actual digest does not match the checkpoint")
    return VerifiedResume(state, expected_base_sha, expected_candidate_sha, trusted_source_id)
