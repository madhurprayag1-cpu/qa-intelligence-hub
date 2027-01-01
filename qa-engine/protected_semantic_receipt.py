"""Inactive detached receipt binding reference; never an authorization gate.

The caller must establish anchor and expected evidence independently, outside
candidate control. This module provides no key store, trusted clock, native
metadata acquisition, registry approval, producer isolation or cryptography.
A matching injected verifier is diagnostic only, not production authority.
The signed receipt is detached from the artifact ZIP (no self-hash).
Producer native run metadata and archive identity must be independently
acquired; a matching candidate claim cannot establish either. Native artifact
listing metadata does not establish its upload attempt/job. A separate trusted
upload association must be supplied; this reference does not create or
authenticate one. Per-case
contract digests are pinned in the inventory and comparison digests bind the
externally observed result, not an implementation of semantic comparison.
"""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import re
from typing import Callable

_SHA = re.compile(r"[a-f0-9]{40}")
_DIGEST = re.compile(r"[a-f0-9]{64}")
_REPO = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+")
_WORKFLOW = re.compile(r"\.github/workflows/[A-Za-z0-9_.-]+\.ya?ml")
_REF = re.compile(r"refs/heads/[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)*")
_RUNNER_JOBS = {
    "pytest": "backend",
    "vitest": "frontend",
    "chromium": "e2e",
    **{runner: f"E2E ({runner})" for runner in ("firefox", "webkit", "mobile-chrome", "mobile-safari")},
}
_MAX_RECEIPT = 48_000_000
_MAX_ARCHIVE = 200_000_000
_MAX_CASES = 30_000
_MAX_JOBS = 100
_MAX_LIFETIME = 3600
_MAX_SIGNATURE = 16_384


@dataclass(frozen=True)
class ReceiptBinding:
    conformant: bool
    blockers: tuple[str, ...]

    @property
    def producer_attested(self) -> bool:
        return False

    @property
    def release_authorized(self) -> bool:
        return False


def _require(condition, message):
    if not condition:
        raise ValueError(message)


def _keys(row, expected):
    return type(row) is dict and set(row) == set(expected)


def _match(pattern, value):
    return type(value) is str and len(value) <= 256 and pattern.fullmatch(value) is not None


def _identifier(value):
    return type(value) is str and 1 <= len(value) <= 768 and all(32 <= ord(c) < 127 for c in value)


def _positive(value):
    return type(value) is int and 0 < value <= 2**63 - 1


def _canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")


def _unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        _require(key not in result, "Duplicate receipt JSON field")
        result[key] = value
    return result


def _validate_anchor(anchor):
    fields = (
        "repository",
        "repository_id",
        "workflow",
        "workflow_id",
        "job_name",
        "ref",
        "revision",
        "key_sha256",
        "role",
        "required_jobs",
        "candidate_repository",
        "registry",
        "case_inventory_sha256",
    )
    _require(_keys(anchor, fields), "Missing or malformed protected control pin")
    _require(
        _match(_REPO, anchor["repository"])
        and _positive(anchor["repository_id"])
        and _match(_WORKFLOW, anchor["workflow"])
        and _positive(anchor["workflow_id"])
        and _identifier(anchor["job_name"])
        and _match(_REF, anchor["ref"])
        and all(part not in {".", ".."} for part in anchor["ref"].split("/"))
        and _match(_SHA, anchor["revision"])
        and _match(_DIGEST, anchor["key_sha256"])
        and anchor["role"] == "independent-semantic-observer"
        and _match(_REPO, anchor["candidate_repository"])
        and anchor["candidate_repository"] != anchor["repository"]
        and _match(_DIGEST, anchor["case_inventory_sha256"]),
        "Invalid independently pinned control identity",
    )
    jobs = anchor["required_jobs"]
    _require(
        type(jobs) is list
        and 0 < len(jobs) <= _MAX_JOBS
        and all(_identifier(name) for name in jobs)
        and len(set(jobs)) == len(jobs)
        and set(_RUNNER_JOBS.values()) <= set(jobs),
        "Missing or duplicate pinned required jobs",
    )


def _validate_expected(anchor, expected, trusted_upload):
    fields = (
        "candidate_repository",
        "candidate_sha",
        "candidate_parent",
        "registry",
        "producer",
        "artifact",
        "producer_upload",
        "jobs",
        "cases",
    )
    _require(_keys(expected, fields), "Missing independently observed evidence")
    _require(
        _match(_REPO, expected["candidate_repository"])
        and expected["candidate_repository"] == anchor["candidate_repository"]
        and _match(_SHA, expected["candidate_sha"])
        and _match(_SHA, expected["candidate_parent"])
        and expected["candidate_sha"] != expected["candidate_parent"],
        "Invalid isolated candidate or detached archive identity",
    )
    producer = expected["producer"]
    _require(
        _keys(
            producer,
            (
                "repository_id",
                "workflow_id",
                "workflow",
                "ref",
                "revision",
                "run_id",
                "attempt",
                "job_id",
                "job_name",
                "status",
            ),
        )
        and all(_positive(producer[field]) for field in ("repository_id", "workflow_id", "run_id", "attempt", "job_id"))
        and producer["repository_id"] == anchor["repository_id"]
        and producer["workflow_id"] == anchor["workflow_id"]
        and producer["workflow"] == anchor["workflow"]
        and producer["ref"] == anchor["ref"]
        and producer["revision"] == anchor["revision"]
        and producer["job_name"] == anchor["job_name"]
        and producer["status"] == "PASS",
        "Missing exact independently observed successful producer identity",
    )
    artifact = expected["artifact"]
    _require(
        _keys(artifact, ("id", "size_in_bytes", "sha256", "repository_id", "run_id", "head_sha", "expired"))
        and _positive(artifact["id"])
        and _positive(artifact["size_in_bytes"])
        and artifact["size_in_bytes"] <= _MAX_ARCHIVE
        and _positive(artifact["repository_id"])
        and artifact["repository_id"] == producer["repository_id"]
        and _positive(artifact["run_id"])
        and artifact["run_id"] == producer["run_id"]
        and artifact["head_sha"] == producer["revision"]
        and artifact["expired"] is False
        and _match(_DIGEST, artifact["sha256"]),
        "Invalid independently observed detached archive identity",
    )
    # GitHub's native artifact listing does not attest the precise producing
    # job/attempt. Require a separate externally authenticated upload binding.
    # Never derive this input from the signed receipt or expected artifact row.
    upload = expected["producer_upload"]
    fields = (
        "repository_id",
        "run_id",
        "attempt",
        "job_id",
        "artifact_id",
        "artifact_size_in_bytes",
        "artifact_sha256",
    )
    _require(
        _keys(trusted_upload, fields)
        and all(_positive(trusted_upload[field]) for field in fields[:-1])
        and _match(_DIGEST, trusted_upload["artifact_sha256"])
        and _keys(upload, fields)
        and _canonical(upload) == _canonical(trusted_upload)
        and trusted_upload["repository_id"] == producer["repository_id"]
        and trusted_upload["run_id"] == producer["run_id"]
        and trusted_upload["attempt"] == producer["attempt"]
        and trusted_upload["job_id"] == producer["job_id"]
        and trusted_upload["artifact_id"] == artifact["id"]
        and trusted_upload["artifact_size_in_bytes"] == artifact["size_in_bytes"]
        and trusted_upload["artifact_sha256"] == artifact["sha256"],
        "Missing or mismatched independently authenticated producer upload association",
    )
    registry = expected["registry"]
    _require(
        _keys(registry, ("revision", "raw_sha256", "canonical_sha256", "source_sha256"))
        and registry["revision"] == expected["candidate_parent"]
        and _canonical(registry) == _canonical(anchor["registry"])
        and all(_match(_DIGEST, registry[field]) for field in ("raw_sha256", "canonical_sha256", "source_sha256")),
        "Missing exact prior-parent registry or source digest",
    )
    jobs = expected["jobs"]
    _require(type(jobs) is list and 0 < len(jobs) <= _MAX_JOBS, "Missing observed job inventory")
    names, ids, attempts, job_bindings = set(), set(), {}, {}
    for job in jobs:
        _require(
            _keys(job, ("name", "run_id", "attempt", "job_id", "status"))
            and _identifier(job["name"])
            and job["status"] == "PASS"
            and all(_positive(job[field]) for field in ("run_id", "attempt", "job_id")),
            "Malformed or nonpassing observed job",
        )
        _require(job["name"] not in names and job["job_id"] not in ids, "Duplicate observed job")
        _require(
            job["job_id"] != producer["job_id"] and job["run_id"] != producer["run_id"],
            "Producer is not separate from candidate runner",
        )
        names.add(job["name"])
        ids.add(job["job_id"])
        run_id, attempt = job["run_id"], job["attempt"]
        job_bindings[job["name"]] = (run_id, attempt, job["job_id"])
        _require(attempts.setdefault(run_id, attempt) == attempt, "Mixed native attempts in one run")
    _require(names == set(anchor["required_jobs"]), "Incomplete or extra observed required job inventory")
    cases = expected["cases"]
    _require(type(cases) is list and 0 < len(cases) <= _MAX_CASES, "Missing or oversized observed case inventory")
    identities = set()
    inventory = []
    runner_artifacts = {}
    for case in cases:
        _require(
            _keys(
                case,
                (
                    "runner",
                    "stable_test_id",
                    "source_sha256",
                    "report_sha256",
                    "events_sha256",
                    "contract_sha256",
                    "comparison_sha256",
                    "status",
                    "run_id",
                    "attempt",
                    "job_id",
                ),
            )
            and type(case["runner"]) is str
            and case["runner"] in _RUNNER_JOBS
            and all(_positive(case[field]) for field in ("run_id", "attempt", "job_id"))
            and (case["run_id"], case["attempt"], case["job_id"]) == job_bindings.get(_RUNNER_JOBS[case["runner"]])
            and _identifier(case["stable_test_id"])
            and case["status"] == "PASS"
            and all(
                _match(_DIGEST, case[field])
                for field in ("source_sha256", "report_sha256", "events_sha256", "contract_sha256", "comparison_sha256")
            ),
            "Malformed or nonpassing observed case",
        )
        identity = (case["runner"], case["stable_test_id"])
        _require(identity not in identities, "Duplicate observed case identity")
        identities.add(identity)
        job_key = (case["runner"], case["run_id"], case["attempt"], case["job_id"])
        digests = (case["report_sha256"], case["events_sha256"])
        _require(
            runner_artifacts.setdefault(job_key, digests) == digests,
            "Inconsistent report or event digests for exact runner job",
        )
        inventory.append((case["runner"], case["stable_test_id"], case["source_sha256"], case["contract_sha256"]))
    _require({runner for runner, _ in identities} == set(_RUNNER_JOBS), "Incomplete mandatory runner families")
    inventory_digest = hashlib.sha256(_canonical(sorted(inventory))).hexdigest()
    _require(inventory_digest == anchor["case_inventory_sha256"], "Complete pinned case inventory mismatch")


def check_receipt(
    *,
    anchor: dict,
    expected: dict,
    receipt_raw: bytes,
    signature: bytes,
    now: int,
    verify_signature: Callable[[str, bytes, bytes], bool] | None = None,
    trusted_upload: dict | None = None,
) -> ReceiptBinding:
    """Check detached bytes against independently established pins/observations.

    A caller-provided signature interface is mandatory and must be implemented
    by a protected trust anchor elsewhere. No production implementation exists.
    All inputs, including the expected observations and clock, require a trusted
    external producer. The trusted upload association must come from an
    independent protected uploader observation, not an inferred native artifact
    listing or the receipt itself. This function cannot prove that the caller
    supplied trusted inputs.
    """
    try:
        _validate_anchor(anchor)
        _validate_expected(anchor, expected, trusted_upload)
        _require(type(receipt_raw) is bytes and 0 < len(receipt_raw) <= _MAX_RECEIPT, "Missing or oversized receipt")
        _require(type(signature) is bytes and 0 < len(signature) <= _MAX_SIGNATURE, "Missing detached signature")
        receipt = json.loads(receipt_raw.decode("utf-8"), object_pairs_hook=_unique_pairs)
        _require(
            _keys(receipt, ("schema_version", "controller", "evidence", "issued_at", "expires_at"))
            and type(receipt["schema_version"]) is int
            and receipt["schema_version"] == 1,
            "Unsupported receipt schema",
        )
        _require(_canonical(receipt) == receipt_raw, "Noncanonical detached receipt bytes")
        expected_controller = {
            key: anchor[key]
            for key in (
                "repository",
                "repository_id",
                "workflow",
                "workflow_id",
                "job_name",
                "ref",
                "revision",
                "key_sha256",
                "role",
            )
        }
        _require(_canonical(receipt["controller"]) == _canonical(expected_controller), "Protected control pin mismatch")
        _require(_canonical(receipt["evidence"]) == _canonical(expected), "Detached observed evidence mismatch")
        issued, expires = receipt["issued_at"], receipt["expires_at"]
        _require(
            _positive(now)
            and _positive(issued)
            and _positive(expires)
            and issued <= now < expires
            and 0 < expires - issued <= _MAX_LIFETIME,
            "Stale or invalid receipt validity window",
        )
        _require(callable(verify_signature), "Missing independent signature verification interface")
        try:
            verified = verify_signature(anchor["key_sha256"], receipt_raw, signature)
        except Exception:  # noqa: BLE001 - external verifier exceptions fail closed
            verified = False
        _require(verified is True, "Detached signature verification unavailable or rejected")
    except (ValueError, TypeError, KeyError, OverflowError, RecursionError):
        # Do not reflect untrusted candidate or artifact content into logs.
        return ReceiptBinding(False, ("Protected receipt binding refused",))
    return ReceiptBinding(True, ())
