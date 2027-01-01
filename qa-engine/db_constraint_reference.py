"""Inactive, prior-main-derived reference for four synthetic flight seat boundary cases.

A matching observation is not an attestation: the caller must independently bind
the native JUnit artifact, exact runner revision, test identity and source.
"""

from __future__ import annotations

PRIOR_MAIN = "89d22bf491f51a2b15e92af2b82f955d87295c4f"
MIGRATION_BLOB = "a533e7223638f668b056fc14cfaf368443e709ea"
PRIOR_TEST_BLOB = "6784022bd63f0d448f895984f8fc8c377a872ad3"
SOURCE = "tests/database/test_check_constraints.py"
CONSTRAINT = "ck_flights_available_seats_within_capacity"
PROPERTY = "qa_db_seat_boundary_v1"
# Only this instrumentation blob and its exact call lines were reviewed.
INSTRUMENTATION_BLOB = "8661a766a5ea53bb7dc8699f5aa449515ecfe6fe"
SOURCE_LINES = {"insert": 334, "update": 354}
CASES = {
    f"{SOURCE}::test_updating_a_flight_out_of_its_seat_range_is_refused[-2]": ("update", -2),
    f"{SOURCE}::test_updating_a_flight_out_of_its_seat_range_is_refused[11]": ("update", 11),
    f"{SOURCE}::test_values_the_code_writes_are_accepted[flight-overrides10]": ("insert", 0),
    f"{SOURCE}::test_values_the_code_writes_are_accepted[flight-overrides11]": ("insert", 10),
}


def observe(*, dialect, operation, seats, capacity, error=None):
    """Capture safe selected fields only; no exception text, query or row IDs."""
    if dialect != "postgresql":
        return None
    if operation not in ("insert", "update") or type(seats) is not int or type(capacity) is not int:
        raise ValueError("invalid synthetic fixture")
    if seats not in (-2, 0, 10, 11) or capacity != 10:
        raise ValueError("outside reviewed synthetic fixture scope")
    sqlstate = constraint = None
    if error is not None:
        orig = error.orig
        sqlstate = getattr(orig, "sqlstate", None) or getattr(orig, "pgcode", None)
        constraint = getattr(getattr(orig, "diag", None), "constraint_name", None)
        # Never expose arbitrary driver values.
        sqlstate = "23514" if sqlstate == "23514" else "unexpected"
        constraint = CONSTRAINT if constraint == CONSTRAINT else "unexpected"
    return {
        "version": 1,
        "dialect": "postgresql",
        "operation": operation,
        "available_seats": seats,
        "total_seats": capacity,
        "accepted": error is None,
        "sqlstate": sqlstate,
        "constraint": constraint,
    }


def matches_reference(nodeid, observation):
    """Strict exact tuple match against independent frozen SQL rule, not model enums."""
    if type(nodeid) is not str:
        return False
    case = CASES.get(nodeid)
    if case is None or type(observation) is not dict:
        return False
    operation, seats = case
    accepted = 0 <= seats <= 10
    expected = {
        "version": 1,
        "dialect": "postgresql",
        "operation": operation,
        "available_seats": seats,
        "total_seats": 10,
        "accepted": accepted,
        "sqlstate": None if accepted else "23514",
        "constraint": None if accepted else CONSTRAINT,
    }
    if set(observation) != set(expected):
        return False
    return all(type(observation[k]) is type(v) and observation[k] == v for k, v in expected.items())


def validate_case_properties(nodeid, properties):
    """Require exactly one strict native property; missing/duplicate is unverified."""
    import json

    def unique_object(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("duplicate JSON key")
            result[key] = value
        return result

    if type(nodeid) is not str or nodeid not in CASES or type(properties) not in (list, tuple):
        return False
    values = []
    for entry in properties:
        if type(entry) not in (tuple, list) or len(entry) != 2:
            return False
        key, value = entry
        if type(key) is not str or type(value) is not str:
            return False
        if key == PROPERTY:
            values.append(value)
    if len(values) != 1 or len(values[0]) > 4096:
        return False
    try:
        record = json.loads(values[0], object_pairs_hook=unique_object)
    except (ValueError, TypeError, RecursionError):
        return False
    if type(record) is not dict or set(record) != {"nodeid", "source", "observation"}:
        return False
    source = record["source"]
    return (
        record["nodeid"] == nodeid
        and type(source) is dict
        and set(source) == {"path", "line"}
        and source["path"] == SOURCE
        and type(source["line"]) is int
        and source["line"] == SOURCE_LINES[CASES[nodeid][0]]
        and matches_reference(nodeid, record["observation"])
    )
