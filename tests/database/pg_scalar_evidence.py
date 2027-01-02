"""PostgreSQL-only scalar evidence for the check-constraint cases. No release authority.

Each call records one number as a JUnit ``user_property`` together with the test
identity and the exact source line of the call site, so a later reader can compare
it with the value the pinned prior contract expects. SQLite never records anything.
"""

import inspect as pyinspect
import json
from pathlib import Path

from sqlalchemy import func, inspect, select

SOURCE = "tests/database/test_check_constraints.py"
PROPERTY = "qa_pg_scalar_v1"
SCALARS = {"sqlstate_code", "row_count_after_flush", "unvalidated_or_missing_checks"}


def _record(request, db, scalar, value):
    if db.bind.dialect.name != "postgresql":
        return
    if scalar not in SCALARS or type(value) is not int:
        raise ValueError("unexpected scalar evidence")
    frame = pyinspect.currentframe()
    caller = frame.f_back.f_back if frame and frame.f_back else None
    try:
        if caller is None:
            raise ValueError("missing native call source")
        path = Path(caller.f_code.co_filename).resolve().relative_to(request.config.rootpath).as_posix()
        if path != SOURCE:
            raise ValueError("unexpected native call source")
        record = {
            "nodeid": request.node.nodeid,
            "source": {"path": path, "line": caller.f_lineno},
            "scalar": scalar,
            "value": value,
        }
    finally:
        del frame, caller
    request.node.user_properties.append((PROPERTY, json.dumps(record, sort_keys=True, separators=(",", ":"))))


def record_sqlstate(request, db, error):
    """The SQLSTATE the database raised, as a number (23514 check, 23505 unique)."""
    if db.bind.dialect.name == "postgresql":  # SQLite errors have no sqlstate
        _record(request, db, "sqlstate_code", int(error.orig.sqlstate))


def record_row_count(request, db, row):
    """How many rows with this row's primary key the database holds after the flush."""
    if db.bind.dialect.name != "postgresql":
        return
    table = inspect(type(row)).local_table
    keys = inspect(type(row)).primary_key
    count = db.scalar(
        select(func.count()).select_from(table).where(*[c == v for c, v in zip(keys, inspect(row).identity)])
    )
    _record(request, db, "row_count_after_flush", int(count))


def record_unvalidated_or_missing(request, db, count):
    _record(request, db, "unvalidated_or_missing_checks", count)
