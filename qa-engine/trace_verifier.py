"""Check one synthetic, normalized airline order-change attempt.

Run: python qa-engine/trace_verifier.py payload.json (or pass JSON on stdin).
The input identifies one expected order, attempt, passenger, segment and new
date. Records are normalized request, response and authoritative final state.
This does not parse XML, contact a service or infer authority from ordering.
"""

import argparse
import json
import sys
from datetime import date
from pathlib import Path
from typing import Any

IDENTITY = ("order_id", "attempt_id")
FIELDS = ("passenger_id", "segment_id", "new_date")
KEYS = (*IDENTITY, *FIELDS)
KINDS = ("request", "response", "state")
OUTCOMES = ("SUCCESS", "COMMITTED", "REJECTED", "PENDING")
PASS = "PASS"
FAIL = "FAIL"
INSUFFICIENT = "INSUFFICIENT_EVIDENCE"


def _check_field(value: object, label: str, *, is_date: bool = False) -> None:
    if not isinstance(value, str) or not value or value.strip() != value:
        raise ValueError(f"{label} must be a nonempty string without surrounding whitespace")
    if is_date:
        try:
            if date.fromisoformat(value).isoformat() == value:
                return
        except ValueError:
            pass
        raise ValueError(f"{label} must be a date in YYYY-MM-DD format")


def _validate(payload: dict[str, Any]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    if not isinstance(payload, dict) or set(payload) != {"expected", "records"}:
        raise ValueError("payload must contain exactly expected and records")
    expected, records = payload["expected"], payload["records"]
    if not isinstance(expected, dict) or set(expected) != set(KEYS):
        raise ValueError("expected requires order_id, attempt_id, passenger_id, segment_id and new_date")
    for key in KEYS:
        _check_field(expected[key], f"expected.{key}", is_date=key == "new_date")
    if not isinstance(records, list):
        raise ValueError("records must be an array")
    for index, row in enumerate(records):
        label = f"records[{index}]"
        if not isinstance(row, dict) or row.get("kind") not in KINDS:
            raise ValueError(f"{label}.kind must be request, response or state")
        if set(row) - {*KEYS, "kind", "outcome", "source", "path"}:
            raise ValueError(f"{label} contains an unknown field")
        for key in IDENTITY:
            _check_field(row.get(key), f"{label}.{key}")
        for key in (*FIELDS, "source", "path"):
            if key in row:
                _check_field(row[key], f"{label}.{key}", is_date=key == "new_date")
        if "outcome" in row:
            outcome = row["outcome"]
            if row["kind"] != "response" or not isinstance(outcome, str) or outcome.upper() not in OUTCOMES:
                raise ValueError(f"{label}.outcome must be SUCCESS, COMMITTED, REJECTED or PENDING on a response")
    return expected, records


def _conflicts(rows: list[dict[str, Any]]) -> bool:
    return any(len({row[key] for row in rows if key in row}) > 1 for key in FIELDS)


def _mismatch(row: dict[str, Any], expected: dict[str, Any]) -> bool:
    return any(key in row and row[key] != expected[key] for key in FIELDS)


def _complete(row: dict[str, Any]) -> bool:
    return all(key in row for key in FIELDS)


def _verdict(status: str, reason: str, expected: dict[str, Any], rows: list[dict[str, Any]]) -> dict[str, Any]:
    evidence = []
    for row in rows:
        keys = (*KEYS, "outcome") if row["kind"] == "response" else KEYS
        wanted = dict(expected)
        if row["kind"] == "response":
            wanted["outcome"] = "SUCCESS"
        evidence.append(
            {
                "source": row.get("source", "synthetic-trace"),
                "path": row.get("path", row["kind"]),
                "expected": wanted,
                "observed": {key: row.get(key) for key in keys},
            }
        )
    return {
        "status": status,
        "reason": reason,
        "evidence": sorted(evidence, key=lambda ref: json.dumps(ref, sort_keys=True)),
    }


def verify_attempt(payload: dict[str, Any]) -> dict[str, Any]:
    """Report separate verdicts, using only records for the exact order and attempt."""
    expected, records = _validate(payload)
    relevant = [row for row in records if all(row[key] == expected[key] for key in IDENTITY)]
    requests = [row for row in relevant if row["kind"] == "request"]
    responses = [row for row in relevant if row["kind"] == "response"]
    states = [row for row in relevant if row["kind"] == "state"]
    if _conflicts(requests):
        request_status, request_reason = INSUFFICIENT, "Conflicting request values for the same attempt."
    elif any(_mismatch(row, expected) for row in requests):
        request_status, request_reason = FAIL, "The request does not match the intended change."
    elif any(_complete(row) for row in requests):
        request_status, request_reason = PASS, "The request matches the intended change."
    else:
        request_status, request_reason = INSUFFICIENT, "No complete request for the target order and attempt."

    accepted = [row for row in responses if row.get("outcome", "").upper() in ("SUCCESS", "COMMITTED")]
    rejected = [row for row in responses if row.get("outcome", "").upper() == "REJECTED"]
    if accepted and rejected:
        txn_status, txn_reason, evidence = (
            INSUFFICIENT,
            "Conflicting terminal responses for the same attempt.",
            [*accepted, *rejected],
        )
    elif rejected:
        txn_status, txn_reason, evidence = FAIL, "The correlated response rejected the change.", rejected
    elif _conflicts(states):
        txn_status, txn_reason, evidence = INSUFFICIENT, "Conflicting authoritative final-state records.", states
    elif any(_mismatch(row, expected) for row in states):
        txn_status, txn_reason, evidence = (
            FAIL,
            "The authoritative final state does not match the intended change.",
            states,
        )
    elif not accepted or not any(_complete(row) for row in states):
        txn_status, txn_reason, evidence = (
            INSUFFICIENT,
            "A correlated successful response and complete authoritative final state are both required.",
            [*responses, *states],
        )
    elif request_status == FAIL:
        txn_status, txn_reason, evidence = (
            FAIL,
            "The completed attempt did not submit the intended change.",
            [*requests, *accepted, *states],
        )
    elif request_status != PASS or any(_mismatch(row, expected) for row in accepted):
        txn_status, txn_reason, evidence = (
            INSUFFICIENT,
            "The response and state do not resolve missing or inconsistent request evidence.",
            [*requests, *accepted, *states],
        )
    else:
        txn_status, txn_reason, evidence = (
            PASS,
            "The intended request, successful response and final state agree.",
            [*requests, *accepted, *states],
        )
    return {
        "request": _verdict(request_status, request_reason, expected, requests),
        "transaction": _verdict(txn_status, txn_reason, expected, evidence),
    }


def main() -> None:
    """Read a normalized synthetic fixture and emit both verdicts as JSON."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", nargs="?", default="-", help="JSON file, or - for stdin")
    args = parser.parse_args()
    try:
        raw = sys.stdin.read() if args.path == "-" else Path(args.path).read_text(encoding="utf-8")
        result = verify_attempt(json.loads(raw))
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
