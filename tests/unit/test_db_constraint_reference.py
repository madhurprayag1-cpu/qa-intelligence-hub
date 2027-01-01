from types import SimpleNamespace

import pytest

from db_constraint_reference import CASES, CONSTRAINT, matches_reference, observe


def db_error(sqlstate="23514", name=CONSTRAINT):
    return SimpleNamespace(orig=SimpleNamespace(sqlstate=sqlstate, diag=SimpleNamespace(constraint_name=name)))


@pytest.mark.parametrize("nodeid,case", CASES.items())
def test_reference_boundary(nodeid, case):
    operation, seats = case
    observed = observe(
        dialect="postgresql",
        operation=operation,
        seats=seats,
        capacity=10,
        error=db_error() if seats < 0 or seats > 10 else None,
    )
    assert matches_reference(nodeid, observed)


@pytest.mark.parametrize("error", [db_error(name="private-other"), db_error(sqlstate="23505"), None])
def test_wrong_native_outcome(error):
    nodeid = next(iter(CASES))
    observation = observe(dialect="postgresql", operation="update", seats=-2, capacity=10, error=error)
    assert not matches_reference(nodeid, observation)
    assert "private-other" not in str(observation)


def test_sqlite_never_proves_postgres():
    assert observe(dialect="sqlite", operation="update", seats=-2, capacity=10, error=db_error()) is None
    assert not matches_reference(next(iter(CASES)), None)


def test_malformed_and_wrong_case_rejected():
    nodeid = next(iter(CASES))
    observation = observe(dialect="postgresql", operation="update", seats=-2, capacity=10, error=db_error())
    assert not matches_reference(nodeid, {**observation, "version": True})
    assert not matches_reference(nodeid, {**observation, "extra": 1})
    assert not matches_reference(nodeid, {k: v for k, v in observation.items() if k != "sqlstate"})
    assert not matches_reference("not-a-case", observation)


def test_native_property_cardinality_and_binding():
    import json

    from db_constraint_reference import PROPERTY, SOURCE, validate_case_properties

    nodeid = next(iter(CASES))
    observation = observe(dialect="postgresql", operation="update", seats=-2, capacity=10, error=db_error())
    record = {"nodeid": nodeid, "source": {"path": SOURCE, "line": 383}, "observation": observation}
    prop = (PROPERTY, json.dumps(record))
    assert validate_case_properties(nodeid, [prop])
    assert not validate_case_properties(nodeid, [])
    assert not validate_case_properties(nodeid, [prop, prop])
    assert not validate_case_properties(nodeid, [(PROPERTY, "{bad")])
    assert not validate_case_properties("wrong-case", [prop])
    assert not validate_case_properties(
        nodeid, [(PROPERTY, json.dumps({**record, "source": {"path": SOURCE, "line": True}}))]
    )
    assert not validate_case_properties(nodeid, [(PROPERTY, '{"nodeid":"a","nodeid":"b"}')])
