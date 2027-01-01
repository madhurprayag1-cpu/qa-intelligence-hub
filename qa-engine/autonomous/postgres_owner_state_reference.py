"""Inactive PostgreSQL transport rehearsal, never an owner authority or native effect executor.

Reuse reference state transitions; an injected fresh session is required. No connection
factory, credential, migration, DDL execution, or production integration is provided.
"""

from __future__ import annotations

from contextlib import contextmanager
from typing import Any, Callable, Iterator

from autonomous.owner_receipts import REPOSITORY_ID
from autonomous.owner_state import SQLiteOwnerState, StateBlocked, TerminalVerifier

_ROLE = "qa_owner_ledger_runtime"


class _Statements:
    """Adapt the fixed, parameterized reference SQL; never accept public SQL inputs."""

    def __init__(self, connection: Any):
        self.connection = connection

    def execute(self, sql: str, params: tuple = ()) -> Any:
        # Only two known SQLite statements use INSERT OR IGNORE. Their conflict
        # target is the relevant immutable identity, not an arbitrary constraint.
        if sql.startswith("INSERT OR IGNORE INTO receipt("):
            sql = sql.replace("INSERT OR IGNORE", "INSERT", 1) + " ON CONFLICT (id) DO NOTHING"
        elif sql.startswith("INSERT OR IGNORE INTO revocation "):
            sql = sql.replace("INSERT OR IGNORE", "INSERT", 1) + " ON CONFLICT (receipt_id) DO NOTHING"
        elif "OR IGNORE" in sql:
            raise StateBlocked("Unsupported reference statement")
        return self.connection.execute(sql.replace("?", "%s"), params)


class PostgresOwnerStateReference(SQLiteOwnerState):
    """Review-only transport, sharing existing transition logic by inheritance.

    The caller must supply a fresh psycopg-style autocommit session with dictionary
    rows, from the separately reviewed restricted runtime role. This is not the
    trusted native controller or clock. Do not use without protected producer and
    terminal verifier, authorized stage provisioning and actual PG concurrency tests.
    """

    def __init__(self, connect: Callable[[], Any], verifier: TerminalVerifier | None = None):
        self._connect = connect
        self._verifier = verifier

    @contextmanager
    def _transaction(self) -> Iterator[Any]:
        db = self._connect()
        started = False
        try:
            if db.autocommit is not True:
                raise StateBlocked("Fresh autocommit session required")
            db.execute("BEGIN ISOLATION LEVEL READ COMMITTED")
            started = True
            # Explicit pg_temp last prevents an implicit temporary relation search
            # before the reviewed schema. Fresh restricted sessions are mandatory.
            db.execute("SET LOCAL search_path = pg_catalog, qa_owner_ledger, pg_temp")
            db.execute("SET LOCAL lock_timeout = '5s'")
            db.execute("SET LOCAL statement_timeout = '10s'")
            row = db.execute("SELECT current_user AS role, session_user AS login").fetchone()
            if row is None or row["role"] != _ROLE or row["login"] != _ROLE:
                raise StateBlocked("Dedicated ledger runtime login and role required")
            # All transitions, including revocation before enrollment, take this
            # single preprovisioned row lock before reading or writing ledger state.
            row = db.execute(
                "SELECT repository_id FROM transaction_guard WHERE repository_id=%s FOR UPDATE",
                (REPOSITORY_ID,),
            ).fetchone()
            if row is None or row["repository_id"] != REPOSITORY_ID:
                raise StateBlocked("Protected repository lock unavailable")
            yield _Statements(db)
            db.execute("COMMIT")
            started = False
        except BaseException:
            if started:
                db.execute("ROLLBACK")
            raise
        finally:
            db.close()
