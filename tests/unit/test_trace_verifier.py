"""Synthetic source, correlation, and verdict tests for the trace pilot."""

import json
import subprocess
import sys
from pathlib import Path

import pytest

from trace_verifier import verify_attempt

EXPECTED = {
    "order_id": "ORDER-01",
    "attempt_id": "B",
    "passenger_id": "P1",
    "segment_id": "S1",
    "new_date": "2027-02-03",
}


def record(kind, **overrides):
    return {
        "kind": kind,
        **EXPECTED,
        "source": f"synthetic-{kind}.json",
        "path": f"/attempt/B/{kind}",
        **overrides,
    }


def verify(*records):
    return verify_attempt({"expected": dict(EXPECTED), "records": list(records)})


@pytest.mark.parametrize(
    ("records", "request_status", "transaction_status"),
    [
        pytest.param(
            (record("request"), record("response", outcome="SUCCESS"), record("state")),
            "PASS",
            "PASS",
            id="success-state",
        ),
        pytest.param(
            (record("request"), record("response", outcome="REJECTED")),
            "PASS",
            "FAIL",
            id="rejected",
        ),
        pytest.param(
            (record("request"), record("response", attempt_id="A", outcome="SUCCESS"), record("state", attempt_id="A")),
            "PASS",
            "INSUFFICIENT_EVIDENCE",
            id="stale-success",
        ),
        pytest.param(
            (
                record("request"),
                record("response", outcome="SUCCESS"),
                record("response", outcome="REJECTED"),
                record("state"),
            ),
            "PASS",
            "INSUFFICIENT_EVIDENCE",
            id="conflicting-terminals",
        ),
        pytest.param(
            (
                record("request", passenger_id="P2"),
                record("response", outcome="SUCCESS"),
                record("state", passenger_id="P2"),
            ),
            "FAIL",
            "FAIL",
            id="wrong-target",
        ),
        pytest.param(
            (record("request"), record("response", outcome="SUCCESS")),
            "PASS",
            "INSUFFICIENT_EVIDENCE",
            id="success-no-state",
        ),
        pytest.param(
            (record("request"), record("state")),
            "PASS",
            "INSUFFICIENT_EVIDENCE",
            id="state-no-response",
        ),
        pytest.param(
            (record("response", outcome="SUCCESS"), record("state")),
            "INSUFFICIENT_EVIDENCE",
            "INSUFFICIENT_EVIDENCE",
            id="missing-request",
        ),
    ],
)
def test_trace_verdict(records, request_status, transaction_status):
    original = json.dumps(records, sort_keys=True)
    result = verify(*records)
    for name, status in (("request", request_status), ("transaction", transaction_status)):
        verdict = result[name]
        assert verdict["status"] == status
        assert isinstance(verdict["reason"], str) and verdict["reason"].strip()
        assert isinstance(verdict["evidence"], list)
    assert json.dumps(records, sort_keys=True) == original
    assert verify(*reversed(records)) == result


def test_trace_rejects_malformed_metadata():
    with pytest.raises(ValueError, match=r"expected[.]attempt_id"):
        verify_attempt({"expected": {**EXPECTED, "attempt_id": None}, "records": []})


def test_trace_keeps_evidence_provenance():
    result = verify(
        record("request"),
        record("response", outcome="REJECTED"),
        record("response", attempt_id="A", outcome="SUCCESS", source="older-success.json"),
    )
    for verdict, kind in (("request", "request"), ("transaction", "response")):
        evidence = result[verdict]["evidence"]
        assert any(
            ref["source"] == f"synthetic-{kind}.json"
            and ref["path"] == f"/attempt/B/{kind}"
            and {"expected", "observed"} <= ref.keys()
            for ref in evidence
        )
        assert all(ref["source"] != "older-success.json" for ref in evidence)


def test_trace_cli_accepts_synthetic_json_on_stdin():
    script = Path(__file__).resolve().parents[2] / "qa-engine" / "trace_verifier.py"
    payload = {"expected": EXPECTED, "records": [record("request"), record("response", outcome="REJECTED")]}
    result = subprocess.run(
        [sys.executable, str(script)], input=json.dumps(payload), text=True, capture_output=True, check=True
    )
    assert {key: value["status"] for key, value in json.loads(result.stdout).items()} == {
        "request": "PASS",
        "transaction": "FAIL",
    }
