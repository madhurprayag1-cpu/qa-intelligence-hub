"""Independent, deny-default contract coverage audit for synthetic typed comparisons.

This verifier consumes explicit expected outcomes from a separately reviewed,
base-trusted registry. It does not derive expected values from candidate tests,
a model, or captured outcomes. Native report/event revision and artifact integrity
must already be independently established by the CI evidence verifier. It cannot
authorize deployment on its own.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
import hashlib
import json
import math
import re
from typing import Any

_SHA = re.compile(r"[a-f0-9]{40}")
_DIGEST = re.compile(r"[a-f0-9]{64}")
_PATH = re.compile(r"[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)*")
_COMPARISONS = ("typed_equality", "native_http_status_equality")

# Registry schema 2 proves a reviewed subset of cases instead of every case.
# The floor below lives in this trusted, prior-revision code, so a candidate or a
# registry cannot lower it: an empty or trimmed registry blocks. Raising or
# lowering it is a reviewed change to this file. 1,071 = the authorization cases
# of the owner-approved scope. The 57 PostgreSQL check-constraint cases were part
# of the first list (1,128) but CI records no comparison for them yet, so on
# 2027-01-02 the owner approved releasing with them reported as unverified. They
# return to the list once CI records their scalars as native comparisons.
# Per-scope minimums: a contract must carry one of these scope tags, and only
# unique, fully verified contracts count toward its scope. Total 1,071.
SCOPE_MINIMUMS = {"authorization": 1071}
MIN_REQUIRED_CASES = sum(SCOPE_MINIMUMS.values())


@dataclass(frozen=True)
class CoverageResult:
    required_cases: int
    fully_verified_cases: int
    blockers: tuple[str, ...]
    unregistered_cases: int = 0

    @property
    def complete(self) -> bool:
        return bool(self.required_cases) and self.fully_verified_cases == self.required_cases and not self.blockers


def _scalar(value: Any) -> bool:
    return type(value) is bool or (type(value) in (int, float) and abs(value) <= 1_000_000 and math.isfinite(value))


def _comparison_value(operator: Any, value: Any) -> bool:
    if operator == "native_http_status_equality":
        return type(value) is int and 100 <= value <= 599
    return operator == "typed_equality" and _scalar(value)


def _identity(value: Any) -> bool:
    return isinstance(value, str) and 1 <= len(value) <= 768 and not any(ord(c) < 32 for c in value)


def _source(value: Any) -> bool:
    return (
        isinstance(value, str)
        and bool(_PATH.fullmatch(value))
        and all(p not in {".", "..", "node_modules", ".venv"} for p in value.split("/"))
    )


def _json_scalar(value: Any) -> Any:
    if not isinstance(value, str):
        raise ValueError("missing scalar")
    parsed = json.loads(value)
    if not _scalar(parsed):
        raise ValueError("unsupported scalar proof")
    return parsed


def _has_coverage_notice(items: Any) -> bool:
    """True when captured evidence is truncated, malformed or carries a gap notice."""
    if items is None:
        return False
    if not isinstance(items, list):
        return True
    return any(not isinstance(item, dict) or item.get("kind") == "coverage_notice" for item in items)


def _malformed_items(items: Any) -> bool:
    """True when captured evidence is not a list of objects. A coverage notice is allowed."""
    if items is None:
        return False
    return not isinstance(items, list) or any(not isinstance(item, dict) for item in items)


def audit_required_coverage(
    *,
    registry: dict[str, Any],
    cases: list[dict[str, Any]],
    verified_native_revision: str,
    trusted_registry_revision: str,
    trusted_registry_sha256: str,
) -> CoverageResult:
    """Compare current evidence against an independent explicit assertion inventory.

    A contract includes all required comparisons for that stable test identity.
    Every expected comparison must be witnessed exactly once, at its declared
    source path/line, with an independently specified expected value. Additional
    or duplicate comparison items block rather than silently ignoring risk. The
    verifier requires one contract for every case, so missing or extra IDs block.
    It never treats a runner PASS or a model's semantic label as complete proof.
    """
    blockers: list[str] = []
    try:
        registry_digest = hashlib.sha256(
            json.dumps(registry, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
        ).hexdigest()
    except (ValueError, TypeError):
        return CoverageResult(len(cases), 0, ("Malformed independently reviewed registry",))
    if (
        not isinstance(verified_native_revision, str)
        or not _SHA.fullmatch(verified_native_revision)
        or not isinstance(trusted_registry_revision, str)
        or not _SHA.fullmatch(trusted_registry_revision)
        or verified_native_revision == trusted_registry_revision
        or not isinstance(trusted_registry_sha256, str)
        or not _DIGEST.fullmatch(trusted_registry_sha256)
        or type(registry.get("schema_version")) is not int
        or registry.get("schema_version") not in (1, 2)
        or registry_digest != trusted_registry_sha256
    ):
        return CoverageResult(len(cases), 0, ("Native or independently reviewed contract revision invalid",))
    contracts = registry.get("cases")
    if not isinstance(contracts, list) or not cases:
        return CoverageResult(len(cases), 0, ("Missing required contract inventory",))
    scoped = registry.get("schema_version") == 2
    floor = sum(SCOPE_MINIMUMS.values())
    if scoped and len(contracts) < floor:
        return CoverageResult(
            len(contracts),
            0,
            (f"Scoped registry has {len(contracts)} required cases; the trusted floor is {floor}",),
        )
    by_id: dict[str, dict] = {}
    for contract in contracts:
        if not isinstance(contract, dict) or not _identity(contract.get("stable_test_id")):
            blockers.append("Invalid contract identity")
            continue
        key = contract["stable_test_id"]
        if registry.get("schema_version") == 2 and contract.get("scope") not in SCOPE_MINIMUMS:
            blockers.append("Invalid contract scope")
            continue
        if key in by_id:
            blockers.append("Duplicate contract identity")
        by_id[key] = contract

    observed_counts = Counter(
        row.get("stable_test_id") for row in cases if isinstance(row, dict) and _identity(row.get("stable_test_id"))
    )
    verified = 0
    unregistered = 0
    verified_by_scope: Counter = Counter()
    for row in cases:
        if not isinstance(row, dict) or not _identity(row.get("stable_test_id")):
            blockers.append("Missing native case identity")
            continue
        key = row["stable_test_id"]
        if scoped and key not in by_id:
            # Outside the reviewed scope: still must have passed natively. Never
            # counted as verified; reported as unregistered (unverified).
            if (
                row.get("status") != "PASS"
                or row.get("evidence_gap") not in (None, False)
                or row.get("commit_sha") != verified_native_revision
                or _malformed_items(row.get("proof_items"))
            ):
                # A coverage notice only says the producer captured less; it is unverified,
                # never a pass for a registered contract (those still reject notices).
                blockers.append(f"Unregistered case did not pass cleanly: {key}")
            else:
                unregistered += 1
            continue
        if observed_counts[key] != 1 or key not in by_id:
            blockers.append(f"Missing or duplicate independently reviewed case contract: {key}")
            continue
        if (
            row.get("commit_sha") != verified_native_revision
            or row.get("status") != "PASS"
            or row.get("evidence_gap") is True
            or not all(
                isinstance(row.get(field), str) and _DIGEST.fullmatch(row[field])
                for field in ("evidence_report_sha256", "evidence_events_sha256")
            )
        ):
            blockers.append(f"Native case evidence unavailable or nonpassing: {key}")
            continue
        required = by_id[key].get("assertions")
        if not isinstance(required, list) or not required:
            blockers.append(f"No required comparison inventory: {key}")
            continue
        wanted = []
        valid = True
        for item in required:
            if (
                not isinstance(item, dict)
                or item.get("comparison") not in _COMPARISONS
                or not _source(item.get("path"))
                or type(item.get("line")) is not int
                or item["line"] < 1
                or not _comparison_value(item.get("comparison"), item.get("expected"))
            ):
                valid = False
                break
            wanted.append(
                (item["comparison"], item["path"], item["line"], type(item["expected"]).__name__, item["expected"])
            )
        if not valid:
            blockers.append(f"Invalid independently reviewed comparison: {key}")
            continue
        items = row.get("proof_items")
        if not isinstance(items, list):
            blockers.append(f"No captured comparisons: {key}")
            continue
        if any(not isinstance(item, dict) or item.get("kind") == "coverage_notice" for item in items):
            blockers.append(f"Captured evidence truncated or malformed: {key}")
            continue
        captured = []
        for item in items:
            if not any(field in item for field in ("expected", "actual", "comparison", "passed")):
                continue
            if (
                item.get("kind") != "assertion"
                or item.get("comparison") not in _COMPARISONS
                or item.get("passed") is not True
            ):
                valid = False
                break
            try:
                expected, actual = _json_scalar(item.get("expected")), _json_scalar(item.get("actual"))
            except (ValueError, TypeError):
                valid = False
                break
            if (
                not _source(item.get("path"))
                or type(item.get("line")) is not int
                or item["line"] < 1
                or not _comparison_value(item["comparison"], expected)
                or not _comparison_value(item["comparison"], actual)
                or type(expected) is not type(actual)
                or expected != actual
            ):
                valid = False
                break
            captured.append((item["comparison"], item["path"], item["line"], type(expected).__name__, expected))
        # Counter, not set: two assertions at the same source site cannot hide
        # under one captured record. The explicit truncation marker blocks above.
        if not valid or Counter(captured) != Counter(wanted):
            blockers.append(f"Required comparison missing, extra, duplicate or mismatched: {key}")
            continue
        verified += 1
        verified_by_scope[by_id[key].get("scope")] += 1

    for key in sorted(set(by_id) - set(observed_counts)):
        blockers.append(f"Required independently reviewed case not executed: {key}")
    if scoped:
        for scope, minimum in SCOPE_MINIMUMS.items():
            if verified_by_scope[scope] < minimum:
                blockers.append(
                    f"Scope {scope}: {verified_by_scope[scope]} verified required cases; the trusted minimum is {minimum}"
                )
        return CoverageResult(len(by_id), verified, tuple(blockers), unregistered)
    return CoverageResult(len(cases), verified, tuple(blockers))
