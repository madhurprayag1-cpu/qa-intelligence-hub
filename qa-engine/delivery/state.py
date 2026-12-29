"""Immutable run-state transitions; caller persists artifacts outside the repo."""

from __future__ import annotations

import re
from dataclasses import dataclass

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
        """Revalidate all transitions on resume; reject forged/out-of-order state."""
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
