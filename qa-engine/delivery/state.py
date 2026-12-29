"""Immutable run-state transitions; caller persists artifacts outside the repo."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from delivery.intake import normalize_paths, valid_sha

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


# The execution envelope is a pure, versioned record of one proposed spend
# attempt. Its digest must be approved by an authenticated owner out of band.
# This module does not authenticate an approver or implement a durable lock.
_ENVELOPE_FIELDS = frozenset(
    {
        "schema_version",
        "repository",
        "owner_login",
        "issue_number",
        "requirement_digest",
        "base_sha",
        "test_source_sha",
        "acceptance_count",
        "expected_coverage",
        "approved_paths",
        "sandbox_image",
        "provider_budget",
        "policy_digest",
        "authorization_id",
        "attempt",
        "issued_at",
        "expires_at",
    }
)
_REPOSITORY = "madhurprayag1-cpu/qa-intelligence-hub"
_OWNER = "madhurprayag1-cpu"
_REFERENCE = re.compile(r"[A-Za-z0-9_.:/-]{1,160}")
_SANDBOX = re.compile(r"ghcr\.io/madhurprayag1-cpu/qa-intelligence-hub-autosdlc-sandbox@sha256:[a-f0-9]{64}")
_MODEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,100}")
_UTC_TIME = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z")
_MAX_ENVELOPE_BYTES = 128_000
# Match the current bounded provider policy as a pure schema; no provider
# import, credential access, billing lookup or model call is performed here.
_BUDGET_LIMITS = {
    "max_input_bytes": (1, 64_000),
    "max_input_tokens": (1, 16_384),
    "max_output_tokens": (1, 4_096),
    "max_total_tokens": (2, 20_480),
    "max_patch_bytes": (1, 128_000),
    "timeout_seconds": (1, 120),
    "max_cost_microusd": (1, 10_000_000),
    "input_rate_microusd_per_million": (1, 1_000_000_000),
    "output_rate_microusd_per_million": (1, 1_000_000_000),
}
_TERMINAL_RESERVATIONS = frozenset({"COMPLETED", "UNKNOWN_SPEND", "ABANDONED"})


def _bounded_int(value: object, low: int, high: int) -> bool:
    return type(value) is int and low <= value <= high


def _reference(value: object) -> bool:
    return isinstance(value, str) and bool(_REFERENCE.fullmatch(value))


def _utc_time(value: object) -> datetime:
    if not isinstance(value, str) or not _UTC_TIME.fullmatch(value):
        raise ValueError("Use an explicit canonical UTC timestamp")
    try:
        return datetime.fromisoformat(value[:-1] + "+00:00")
    except ValueError as exc:
        raise ValueError("Invalid execution timestamp") from exc


def _now_utc(now: datetime) -> datetime:
    if not isinstance(now, datetime) or now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("A trusted timezone-aware verification time is required")
    return now.astimezone(timezone.utc)


def _unique_object(pairs: list[tuple[str, object]]) -> dict:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate execution-envelope key")
        result[key] = value
    return result


def _cost_estimate(budget: dict, input_tokens: int, output_tokens: int) -> int:
    numerator = (
        input_tokens * budget["input_rate_microusd_per_million"]
        + output_tokens * budget["output_rate_microusd_per_million"]
    )
    return (numerator + 999_999) // 1_000_000


def _validate_budget(budget: object) -> None:
    if not isinstance(budget, dict) or set(budget) != set(_BUDGET_LIMITS) | {"provider_name", "model"}:
        raise ValueError("Missing, unknown or ambiguous provider-budget fields")
    # Only the current metered live provider has a bounded transport in this
    # pilot. Other provider implementations require a separately reviewed policy.
    if (
        budget["provider_name"] != "openai"
        or not isinstance(budget["model"], str)
        or not _MODEL.fullmatch(budget["model"])
    ):
        raise ValueError("An explicitly approved supported provider and model are required")
    if any(not _bounded_int(budget[key], *limit) for key, limit in _BUDGET_LIMITS.items()):
        raise ValueError("Invalid explicit token, time, byte, rate or cost ceiling")
    if (
        budget["max_output_tokens"] >= budget["max_total_tokens"]
        or _cost_estimate(budget, 1, budget["max_output_tokens"]) > budget["max_cost_microusd"]
    ):
        raise ValueError("Token or cost ceilings cannot fit the fixed output bound")


def _validate_coverage(coverage: object, count: int) -> None:
    if not isinstance(coverage, list) or len(coverage) != count:
        raise ValueError("Every acceptance criterion needs independently expected testcase identities")
    for index, entry in enumerate(coverage):
        if (
            not isinstance(entry, dict)
            or set(entry) != {"criterion_index", "case_ids"}
            or not _bounded_int(entry["criterion_index"], index, index)
        ):
            raise ValueError("Noncanonical or duplicate acceptance criterion identity")
        cases = entry["case_ids"]
        if (
            not isinstance(cases, list)
            or not 1 <= len(cases) <= 100
            or any(
                not isinstance(case, list)
                or len(case) != 2
                or any(
                    not isinstance(part, str) or not 1 <= len(part) <= 256 or not part.strip() or not part.isprintable()
                    for part in case
                )
                for case in cases
            )
        ):
            raise ValueError("Invalid exact testcase identities")
        if len({tuple(case) for case in cases}) != len(cases):
            raise ValueError("Duplicate testcase identity in acceptance criterion")


def _validate_envelope(data: dict) -> None:
    if not isinstance(data, dict) or set(data) != _ENVELOPE_FIELDS or not _bounded_int(data["schema_version"], 1, 1):
        raise ValueError("Unknown or incomplete execution-envelope schema")
    if data["repository"] != _REPOSITORY or data["owner_login"] != _OWNER:
        raise ValueError("Execution envelope outside the approved owner/repository")
    if (
        not _bounded_int(data["issue_number"], 1, 2**31 - 1)
        or not valid_digest(data["requirement_digest"])
        or not valid_sha(data["base_sha"])
        or not valid_sha(data["test_source_sha"])
        or not valid_digest(data["policy_digest"])
        or not _reference(data["authorization_id"])
        or not _bounded_int(data["attempt"], 1, 1000)
        or not _bounded_int(data["acceptance_count"], 1, 20)
    ):
        raise ValueError("Invalid requirement, verified revision, policy or attempt identity")
    _validate_coverage(data["expected_coverage"], data["acceptance_count"])
    if not isinstance(data["approved_paths"], list):
        raise ValueError("An exact approved path list is required")
    paths = normalize_paths(data["approved_paths"])
    if any(path.startswith("frontend/src/generated/") for path in paths):
        raise ValueError("Generated source must not be patched by a candidate")
    if not isinstance(data["sandbox_image"], str) or not _SANDBOX.fullmatch(data["sandbox_image"]):
        raise ValueError("A fixed project sandbox image digest is required")
    _validate_budget(data["provider_budget"])
    issued, expires = _utc_time(data["issued_at"]), _utc_time(data["expires_at"])
    if not timedelta(0) < expires - issued <= timedelta(hours=24):
        raise ValueError("Execution authorization must expire within a 24-hour window")


@dataclass(frozen=True)
class ExecutionEnvelope:
    """Canonical immutable JSON; digest alone is not proof of owner approval."""

    canonical_json: str

    @classmethod
    def from_dict(cls, data: dict) -> ExecutionEnvelope:
        _validate_envelope(data)
        canonical = json.dumps(data, ensure_ascii=True, sort_keys=True, separators=(",", ":"), allow_nan=False)
        if len(canonical.encode("utf-8")) > _MAX_ENVELOPE_BYTES:
            raise ValueError("Execution envelope too large")
        return cls(canonical)

    @classmethod
    def from_json(cls, raw: str | bytes) -> ExecutionEnvelope:
        if isinstance(raw, bytes):
            try:
                raw = raw.decode("utf-8")
            except UnicodeDecodeError as exc:
                raise ValueError("Execution envelope must be UTF-8 JSON") from exc
        if not isinstance(raw, str) or len(raw.encode("utf-8")) > _MAX_ENVELOPE_BYTES:
            raise ValueError("Execution envelope must be bounded JSON")
        try:
            data = json.loads(raw, object_pairs_hook=_unique_object)
        except (ValueError, RecursionError) as exc:
            raise ValueError("Invalid execution-envelope JSON") from exc
        return cls.from_dict(data)

    def to_dict(self) -> dict:
        return json.loads(self.canonical_json)

    @property
    def digest(self) -> str:
        return hashlib.sha256(self.canonical_json.encode("utf-8")).hexdigest()

    @property
    def reservation_id(self) -> str:
        return hashlib.sha256(f"qa-hub-autosdlc-spend-reservation-v1:{self.digest}".encode("ascii")).hexdigest()


def _checked_envelope(envelope: ExecutionEnvelope) -> dict:
    if not isinstance(envelope, ExecutionEnvelope) or ExecutionEnvelope.from_json(envelope.canonical_json) != envelope:
        raise ValueError("Noncanonical or invalid execution envelope")
    return envelope.to_dict()


def _active_window(data: dict, now: datetime) -> None:
    current = _now_utc(now)
    if not _utc_time(data["issued_at"]) <= current < _utc_time(data["expires_at"]):
        raise ValueError("Execution authorization is expired or not yet valid")


def verify_execution_envelope(
    envelope: ExecutionEnvelope,
    *,
    approved_envelope_digest: str,
    expected_requirement_digest: str,
    expected_base_sha: str,
    expected_test_source_sha: str,
    expected_acceptance_count: int,
    trusted_policy_digest: str,
    trusted_authorization_id: str,
    now: datetime,
) -> ExecutionEnvelope:
    """Validate against independently authenticated owner approval and context.

    The caller must authenticate the approval, verify the current main commit,
    and verify the independent test-source provenance. Candidate or model
    data cannot supply these trusted arguments. The result grants no live
    authority; a durable one-use claim is still required before any spend.
    """
    data = _checked_envelope(envelope)
    if (
        not valid_digest(approved_envelope_digest)
        or envelope.digest != approved_envelope_digest
        or data["requirement_digest"] != expected_requirement_digest
        or data["base_sha"] != expected_base_sha
        or data["test_source_sha"] != expected_test_source_sha
        or not _bounded_int(expected_acceptance_count, 1, 20)
        or data["acceptance_count"] != expected_acceptance_count
        or data["policy_digest"] != trusted_policy_digest
        or data["authorization_id"] != trusted_authorization_id
    ):
        raise ValueError("Execution envelope differs from the owner-approved identity or context")
    _active_window(data, now)
    return envelope


@dataclass(frozen=True)
class SpendReservation:
    """Pure state for a prospective durable claim; never a spend/replay permit."""

    envelope_digest: str
    reservation_id: str
    attempt: int
    phase: str = "UNRESERVED"
    claim_id: str | None = None
    # Measured input/output tokens and the estimate under approved price ceilings,
    # not a provider invoice.
    usage: tuple[int, int, int] | None = None
    replay_authorized: bool = False

    def to_dict(self) -> dict:
        return {
            "envelope_digest": self.envelope_digest,
            "reservation_id": self.reservation_id,
            "attempt": self.attempt,
            "phase": self.phase,
            "claim_id": self.claim_id,
            "usage": list(self.usage) if self.usage is not None else None,
            "replay_authorized": False,
        }


def new_reservation(envelope: ExecutionEnvelope) -> SpendReservation:
    """Return deterministic identity only, not an actual durable reservation."""
    data = _checked_envelope(envelope)
    return SpendReservation(envelope.digest, envelope.reservation_id, data["attempt"])


def _checked_usage(usage: object, budget: dict) -> tuple[int, int, int]:
    if not isinstance(usage, dict) or set(usage) != {"input_tokens", "output_tokens", "estimated_cost_microusd"}:
        raise ValueError("Completed reservation requires measured token and rate-ceiling estimate evidence")
    tokens_in, tokens_out, estimated = (
        usage[name] for name in ("input_tokens", "output_tokens", "estimated_cost_microusd")
    )
    if (
        not _bounded_int(tokens_in, 1, budget["max_input_tokens"])
        or not _bounded_int(tokens_out, 0, budget["max_output_tokens"])
        or tokens_in + tokens_out > budget["max_total_tokens"]
        or not _bounded_int(estimated, 0, budget["max_cost_microusd"])
        or estimated != _cost_estimate(budget, tokens_in, tokens_out)
    ):
        raise ValueError("Measured usage violates the owner-approved execution ceiling")
    return tokens_in, tokens_out, estimated


def _checked_reservation(reservation: SpendReservation, envelope: ExecutionEnvelope) -> dict:
    data = _checked_envelope(envelope)
    if (
        not isinstance(reservation, SpendReservation)
        or reservation.envelope_digest != envelope.digest
        or reservation.reservation_id != envelope.reservation_id
        or type(reservation.attempt) is not int
        or reservation.attempt != data["attempt"]
        or reservation.phase not in {"UNRESERVED", "RESERVED"} | _TERMINAL_RESERVATIONS
        or reservation.replay_authorized is not False
        or (reservation.phase == "UNRESERVED" and reservation.claim_id is not None)
        or (reservation.phase != "UNRESERVED" and not _reference(reservation.claim_id))
    ):
        raise ValueError("Reservation identity, claim or state differs from the envelope")
    if reservation.phase == "COMPLETED":
        if not isinstance(reservation.usage, tuple) or len(reservation.usage) != 3:
            raise ValueError("Completed reservation lacks measured usage")
        _checked_usage(
            dict(zip(("input_tokens", "output_tokens", "estimated_cost_microusd"), reservation.usage)),
            data["provider_budget"],
        )
    elif reservation.usage is not None:
        raise ValueError("Unexpected usage on a non-completed reservation")
    return data


def transition_reservation(
    reservation: SpendReservation,
    envelope: ExecutionEnvelope,
    *,
    phase: str,
    claim_id: str,
    now: datetime,
    usage: dict | None = None,
) -> SpendReservation:
    """Check the transition after external atomic claim/reconciliation.

    A trusted external store must atomically claim the deterministic identity;
    constructing or advancing this pure record cannot perform that operation.
    RESERVED and UNKNOWN_SPEND are never retryable. ABANDONED is not proof of
    zero spend. Recording reconciliation is allowed after the envelope expires.
    """
    data = _checked_reservation(reservation, envelope)
    current = _now_utc(now)
    if current < _utc_time(data["issued_at"]) or not _reference(claim_id):
        raise ValueError("Invalid reservation verification time or trusted claim identity")
    if reservation.phase == "UNRESERVED" and phase == "RESERVED" and usage is None:
        _active_window(data, now)
        return SpendReservation(envelope.digest, envelope.reservation_id, data["attempt"], phase, claim_id)
    if reservation.phase != "RESERVED" or phase not in _TERMINAL_RESERVATIONS or claim_id != reservation.claim_id:
        raise ValueError("Reservation may not be replayed or re-claimed")
    if phase == "COMPLETED":
        recorded = _checked_usage(usage, data["provider_budget"])
    elif usage is not None:
        raise ValueError("Unknown/abandoned spend must not claim a known complete measurement")
    else:
        recorded = None
    return SpendReservation(envelope.digest, envelope.reservation_id, data["attempt"], phase, claim_id, recorded)


def next_attempt_reservation(
    previous: SpendReservation,
    previous_envelope: ExecutionEnvelope,
    replacement: ExecutionEnvelope,
    *,
    approved_replacement_digest: str,
    now: datetime,
) -> SpendReservation:
    """Prepare another identity only after a terminal claim and new explicit approval.

    The replacement digest must come from a separately authenticated owner
    approval and undergo the normal independent context verification. A new
    attempt never mutates, erases or releases the earlier durable reservation.
    """
    old = _checked_reservation(previous, previous_envelope)
    new = _checked_envelope(replacement)
    _active_window(new, now)
    if (
        previous.phase not in _TERMINAL_RESERVATIONS
        or not valid_digest(approved_replacement_digest)
        or replacement.digest != approved_replacement_digest
        or replacement.digest == previous_envelope.digest
        or new["attempt"] != old["attempt"] + 1
        or new["authorization_id"] == old["authorization_id"]
        or any(
            new[field] != old[field]
            for field in (
                "repository",
                "owner_login",
                "issue_number",
                "requirement_digest",
                "base_sha",
                "approved_paths",
            )
        )
    ):
        raise ValueError("Another attempt requires a terminal prior claim and a distinct owner-approved envelope")
    return new_reservation(replacement)
