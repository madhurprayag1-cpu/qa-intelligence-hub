"""Inactive review-only independent business outcome oracle.

Expected values are frozen from reviewed prior-main payment pilot requirement
and fixed 249.99 EUR, one-seat, zero-ancillary test fixture. They are NOT derived
from the candidate payment or booking response. Caller must independently
authenticate native run, source blob, report identity and integrity before trust.
"""

import hashlib
import json
import xml.etree.ElementTree as ET
from pathlib import Path

PRIOR_REVISION = "89d22bf491f51a2b15e92af2b82f955d87295c4f"
PRIOR_REQUIREMENT_BLOB = "bd4936f57b9eaeeb0adfd8a5f05a828f0a223f04"
PRIOR_PILOT_DOC_BLOB = "9733b05dcb01a250cd5b160fdb9a9151bc83fbbe"
PRIOR_TEST_BLOB = "98dfffa6e1461e09a64e27f31f190b307d37d82a"
CAPTURE_BLOB = "448167fbc7297dc554ec5fb7956b2bc60fc7029c"
PATH = "tests/resilience/test_payment_idempotency.py"
CLASS = "tests.resilience.test_payment_idempotency"


def stage(name, line, **values):
    return {"stage": name, "path": PATH, "line": line, "values": values}


def booking():
    return stage(
        "booking", 113, http=201, seats=1, base_cents=24999, ancillary_cents=0, total_cents=24999, status="CONFIRMED"
    )


def ledger(name="ledger", cents=24999):
    return stage(
        name,
        148,
        row_count=1,
        booking_match=True,
        booking_cents=24999,
        ledger_cents=cents,
        persisted_booking_cents=24999,
        currency="EUR",
        payment_status="PAID",
        authorization="AUTHORIZED",
        retry_count=0,
        has_refs=True,
        booking_status="PAID",
        available_seats=0,
        same_as_original=True,
    )


def lost_ack(cold):
    return [
        booking(),
        stage("ack", 199, http=201, completed=True, dropped=True),
        ledger(),
        stage("retry", 234, http=409 if cold else 201, replay=not cold, same_as_original=not cold, cold_cache=cold),
        stage("reconcile", 247, http=200, same_as_original=True),
        ledger("final_ledger"),
    ]


EXPECTED = {
    "test_lost_payment_ack_retry_preserves_one_charge[same-instance]": lost_ack(False),
    "test_lost_payment_ack_retry_preserves_one_charge[lost-instance-cache]": lost_ack(True),
    "test_overlapping_same_key_payment_rejects_inflight_duplicate": [
        booking(),
        stage("overlap", 287, insert_started=True, duplicate_http=409, accepted_http=201),
        ledger(),
        stage("replay", 299, http=201, replay=True, accepted_matches=True, same_as_original=True),
        ledger("final_ledger"),
    ],
    # Exact expected negative control: +75.50 EUR simulated defect is detected.
    # A conformant control is NOT evidence that this drifted charge succeeded.
    "test_payment_evidence_rejects_successful_but_drifted_charge": [
        booking(),
        stage("drift_http", 319, http=201),
        ledger("drift_ledger", 32549),
        stage("drift_detected", 322, detected=True),
    ],
}


def _strict_equal(observed, expected):
    if type(observed) is not type(expected):
        return False
    if type(expected) is list:
        return len(observed) == len(expected) and all(
            _strict_equal(x, y) for x, y in zip(observed, expected, strict=True)
        )
    if type(expected) is dict:
        return observed.keys() == expected.keys() and all(_strict_equal(observed[k], v) for k, v in expected.items())
    return observed == expected


def verify_case(case, stages):
    return type(case) is str and case in EXPECTED and _strict_equal(stages, EXPECTED[case])


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate key")
        result[key] = value
    return result


def verify_junit(path, *, report_sha256, source_blob):
    """Return conformant/blocked case names; deny malformed or unbound report.

    Supplied digest and source blob do not themselves prove protected provenance.
    Native GitHub workflow/run/attempt and source attestation remain external.
    """
    blocked = list(EXPECTED)
    if source_blob != CAPTURE_BLOB or type(report_sha256) is not str:
        return {"complete": False, "conformant": [], "blocked": blocked}
    try:
        with Path(path).open("rb") as stream:
            raw = stream.read(32 * 1024 * 1024 + 1)
        if (
            len(raw) > 32 * 1024 * 1024
            or hashlib.sha256(raw).hexdigest() != report_sha256
            or b"<!DOCTYPE" in raw.upper()
            or b"<!ENTITY" in raw.upper()
        ):
            raise ValueError("unbound or unsupported artifact")
        xml = ET.fromstring(raw)
        if xml.tag not in {"testsuite", "testsuites"}:
            raise ValueError("invalid report")
        candidates = [node for node in xml.iter("testcase") if node.get("classname") == CLASS]
        if len(candidates) != len(EXPECTED) or {node.get("name") for node in candidates} != set(EXPECTED):
            raise ValueError("missing or duplicate scoped case")
        conformant = []
        for node in candidates:
            case = node.get("name")
            if any(node.find(tag) is not None for tag in ("failed", "failure", "error", "skipped")):
                continue
            properties = node.findall("./properties/property")
            values = []
            for prop in properties:
                if prop.get("name") != "payment_family_v1":
                    continue
                value = prop.get("value")
                if type(value) is not str or len(value) > 4096 or set(prop.attrib) != {"name", "value"}:
                    raise ValueError("malformed property")
                values.append(json.loads(value, object_pairs_hook=_unique_object))
            if verify_case(case, values):
                conformant.append(case)
        blocked = [case for case in EXPECTED if case not in conformant]
        return {"complete": not blocked, "conformant": conformant, "blocked": blocked}
    except (OSError, TypeError, ValueError, OverflowError, RecursionError, ET.ParseError):
        return {"complete": False, "conformant": [], "blocked": list(EXPECTED)}
