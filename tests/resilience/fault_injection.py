"""Fault-injection helpers for the resilience suite (gap review S11).

Faults are injected below the ORM, at the DBAPI cursor, through SQLAlchemy's
``before_cursor_execute`` engine event. Routes, sessions and the connection
pool are the real ones, so a test sees exactly what a production request sees
when the database stalls or drops a statement. The injected error is the
driver's own ``OperationalError`` class, which SQLAlchemy wraps into
``sqlalchemy.exc.OperationalError`` just like a real outage.

The message is chosen so that no dialect treats it as a disconnect: a
"disconnect" would invalidate the pooled connection, and on the hermetic
SQLite fixture (one shared in-memory connection) that would drop the database
for every later test.
"""

from __future__ import annotations

import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Callable, Iterator

from sqlalchemy import event
from sqlalchemy.engine import Engine

from app.db.database import get_db
from app.main import app

OUTAGE_MESSAGE = "simulated database outage (resilience suite)"

StatementFilter = Callable[[str], bool]


def active_engine() -> Engine:
    """The engine the running app uses for ``get_db`` (PostgreSQL or the SQLite fixture)."""
    provider = app.dependency_overrides.get(get_db, get_db)
    generator = provider()
    session = next(generator)
    try:
        return session.get_bind()
    finally:
        generator.close()


def any_statement(_: str) -> bool:
    return True


def statement_starts_with(prefix: str) -> StatementFilter:
    wanted = prefix.upper()
    return lambda statement: statement.lstrip().upper().startswith(wanted)


def statement_contains(fragment: str) -> StatementFilter:
    wanted = fragment.lower()
    return lambda statement: wanted in statement.lower()


@dataclass
class FaultRecord:
    """What the injector saw while it was active."""

    statements: list[str] = field(default_factory=list)
    faulted: int = 0


@contextmanager
def database_fault(
    *,
    fail: bool = False,
    delay_seconds: float = 0.0,
    when: StatementFilter = any_statement,
    engine: Engine | None = None,
) -> Iterator[FaultRecord]:
    """Delay and/or fail every statement that ``when`` matches while the block runs.

    Every executed statement is recorded, matched or not, so a test can also
    assert what the app did NOT send (for example a statement timeout).
    """
    target = engine or active_engine()
    record = FaultRecord()

    def _inject(conn, cursor, statement, parameters, context, executemany):
        record.statements.append(statement)
        if not when(statement):
            return
        record.faulted += 1
        if delay_seconds:
            time.sleep(delay_seconds)
        if fail:
            raise conn.dialect.dbapi.OperationalError(OUTAGE_MESSAGE)

    event.listen(target, "before_cursor_execute", _inject)
    try:
        yield record
    finally:
        event.remove(target, "before_cursor_execute", _inject)


@contextmanager
def app_session():
    """A short-lived session from the same factory the app uses."""
    provider = app.dependency_overrides.get(get_db, get_db)
    generator = provider()
    session = next(generator)
    try:
        yield session
    finally:
        generator.close()
