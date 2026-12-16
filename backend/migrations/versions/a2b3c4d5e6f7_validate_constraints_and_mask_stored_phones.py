"""data: validate NOT VALID constraints and mask stored phones (owner steps, automated)

Revision ID: a2b3c4d5e6f7
Revises: f6a7b8c9d0e1
Create Date: 2026-12-15 18:00:00.000000

Runs the two data steps of docs/DB_OWNER_STEPS.md at the next production
deploy (``backend/vercel_migrate.py``), so nobody has to run them by hand.
PostgreSQL only: on any other dialect it logs a line and does nothing.

It never fails the deploy because of old data:

1. **Mask stored phones** (same rule and selection as
   ``scripts/db/mask_stored_phones.py``, through ``app.core.phone_masking``):
   ``healthcare_patients.phone_masked`` and the phone keys of
   ``ecommerce_orders.shipping_address`` become ``***-***-NNNN``. Telecom
   MSISDNs and call-record destinations stay in full by design. Idempotent: a
   masked value is never matched again. Each table runs in its own SAVEPOINT;
   an error rolls that table back and is logged by class name only. Only
   counts are logged, never a phone number.
2. **Validate constraints**: every constraint in the public schema with
   ``pg_constraint.convalidated = false`` (the ones the migrations added
   NOT VALID; ``scripts/db/validate_constraints.sql`` lists them) gets
   ``ALTER TABLE ... VALIDATE CONSTRAINT`` in its own SAVEPOINT. When old rows
   break it, the SAVEPOINT is rolled back and the constraint stays NOT VALID;
   the log names the constraint and table, never row values. New rows are
   checked either way. A summary line gives the counts and the names left
   unvalidated; ``scripts/db/preflight_violations.sql`` shows which rows to fix.

Only ``lock_timeout`` / ``statement_timeout`` (live traffic, not old data)
still fail the build, exactly like any other blocked migration: the whole
upgrade is rolled back and the next deploy retries it.

Masking runs first, so a later rule on the stored phone form would see only
masked values.

downgrade() does nothing: masking is irreversible by design (the full numbers
are gone), and a validated constraint is harmless to keep.
"""

from __future__ import annotations

import json
import logging
import sys
from pathlib import Path
from typing import Any, Callable, Sequence, Union

import sqlalchemy as sa
from alembic import context, op

# vercel_migrate.py runs from backend/ with only backend/ on the path, but
# app.core.phone_masking imports the top-level ``domains`` package, which needs
# qa-engine/ (domain_registry). Add both the way api/index.py does; append, so
# nothing already on the path is shadowed.
_REPO_ROOT = Path(__file__).resolve().parents[3]
for _extra in (_REPO_ROOT, _REPO_ROOT / "qa-engine"):
    if _extra.is_dir() and str(_extra) not in sys.path:
        sys.path.append(str(_extra))

from app.core.phone_masking import mask_phone, mask_phone_fields, needs_masking, unmasked_phone_keys  # noqa: E402

revision: str = "a2b3c4d5e6f7"
down_revision: Union[str, Sequence[str], None] = "f6a7b8c9d0e1"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

log = logging.getLogger("alembic.runtime.migration")


def _say(level: int, message: str, *args: Any) -> None:
    """Log a line. vercel_migrate.py configures no logging, so there the line is
    printed instead, to show up in the Vercel build log."""
    if _has_real_handler() and log.isEnabledFor(level):
        log.log(level, message, *args)
    else:
        print("[QAH] " + (message % args), flush=True)


def _has_real_handler() -> bool:
    """True when a handler other than a NullHandler would receive the record."""
    logger: logging.Logger | None = log
    while logger is not None:
        if any(not isinstance(h, logging.NullHandler) for h in logger.handlers):
            return True
        logger = logger.parent if logger.propagate else None
    return False


BATCH_SIZE = 500

UNVALIDATED_CONSTRAINTS_SQL = sa.text(
    "SELECT c.conname, t.relname "
    "FROM pg_constraint c "
    "JOIN pg_class t ON t.oid = c.conrelid "
    "JOIN pg_namespace n ON n.oid = t.relnamespace "
    "WHERE n.nspname = 'public' AND NOT c.convalidated "
    "ORDER BY t.relname, c.conname"
)


def _load_json(value: Any) -> Any:
    if isinstance(value, (str, bytes)):
        try:
            return json.loads(value)
        except ValueError:
            return None
    return value


# (table, primary key, column, how many unmasked phones a value holds, masked value, column type)
PhoneTarget = tuple[str, str, str, Callable[[Any], int], Callable[[Any], Any], Any]

PHONE_TARGETS: tuple[PhoneTarget, ...] = (
    (
        "healthcare_patients",
        "id",
        "phone_masked",
        lambda value: 1 if needs_masking(value) else 0,
        mask_phone,
        sa.String(),
    ),
    (
        "ecommerce_orders",
        "order_id",
        "shipping_address",
        lambda value: len(unmasked_phone_keys(_load_json(value))),
        lambda value: mask_phone_fields(_load_json(value)),
        sa.JSON(),
    ),
)


# lock_not_available (lock_timeout) and query_canceled (statement_timeout):
# live traffic or a stuck statement, not old data. These fail the build like
# any other blocked migration (backend/vercel_migrate.py rolls the whole
# upgrade back, so the next deploy retries), instead of silently leaving a
# constraint unvalidated or phones unmasked for good.
TRANSIENT_SQLSTATES = frozenset({"55P03", "57014"})


def _sqlstate(exc: BaseException) -> str | None:
    orig = getattr(exc, "orig", None)
    return getattr(orig, "sqlstate", None) or getattr(orig, "pgcode", None)


def _quote(conn: sa.engine.Connection, name: str) -> str:
    return conn.dialect.identifier_preparer.quote(name)


def _has_column(conn: sa.engine.Connection, table: str, column: str) -> bool:
    inspector = sa.inspect(conn)
    if not inspector.has_table(table):
        return False
    return column in {c["name"] for c in inspector.get_columns(table)}


def _mask_target(conn: sa.engine.Connection, target: PhoneTarget) -> tuple[int, int]:
    """Masks one column in keyset batches; returns (rows scanned, rows changed)."""
    table, pk, column, needs, mask, value_type = target
    q_table, q_pk, q_col = _quote(conn, table), _quote(conn, pk), _quote(conn, column)
    update = sa.text(f"UPDATE {q_table} SET {q_col} = :value WHERE {q_pk} = :pk").bindparams(
        sa.bindparam("value", type_=value_type)
    )
    scanned = changed = 0
    after = None
    while True:
        where = f"{q_col} IS NOT NULL" + ("" if after is None else f" AND {q_pk} > :after")
        params: dict[str, Any] = {"size": BATCH_SIZE}
        if after is not None:
            params["after"] = after
        rows = conn.execute(
            sa.text(f"SELECT {q_pk}, {q_col} FROM {q_table} WHERE {where} ORDER BY {q_pk} LIMIT :size"), params
        ).all()
        for pk_value, value in rows:
            scanned += 1
            if needs(value):
                conn.execute(update, {"value": mask(value), "pk": pk_value})
                changed += 1
        if len(rows) < BATCH_SIZE:
            return scanned, changed
        after = rows[-1][0]


def mask_stored_phones(conn: sa.engine.Connection) -> None:
    for target in PHONE_TARGETS:
        table, _, column = target[:3]
        if not _has_column(conn, table, column):
            _say(logging.INFO, "mask stored phones: %s.%s not found, skipped", table, column)
            continue
        savepoint = conn.begin_nested()
        try:
            scanned, changed = _mask_target(conn, target)
        except sa.exc.DBAPIError as exc:
            savepoint.rollback()
            if _sqlstate(exc) in TRANSIENT_SQLSTATES:
                raise
            # The exception text can hold a value: log its class only.
            _say(logging.WARNING, "mask stored phones: %s.%s left as it was (%s)", table, column, type(exc).__name__)
            continue
        savepoint.commit()
        _say(
            logging.INFO, "mask stored phones: %s.%s rows scanned=%d, rows changed=%d", table, column, scanned, changed
        )
    _say(logging.INFO, "mask stored phones: telecom MSISDN and call-record destination kept in full by design")


def validate_constraints(conn: sa.engine.Connection) -> tuple[list[str], list[str]]:
    """VALIDATE every unvalidated public constraint; returns (validated, left unvalidated)."""
    validated: list[str] = []
    left: list[str] = []
    for name, table in conn.execute(UNVALIDATED_CONSTRAINTS_SQL).all():
        savepoint = conn.begin_nested()
        try:
            conn.execute(sa.text(f"ALTER TABLE {_quote(conn, table)} VALIDATE CONSTRAINT {_quote(conn, name)}"))
        except sa.exc.DBAPIError as exc:
            savepoint.rollback()
            sqlstate = _sqlstate(exc) or "unknown"
            if sqlstate in TRANSIENT_SQLSTATES:
                raise
            # Never the exception text: PostgreSQL's DETAIL can quote the failing row.
            _say(
                logging.WARNING,
                "validate constraints: %s on %s left unvalidated (%s, SQLSTATE %s); "
                "see scripts/db/preflight_violations.sql",
                name,
                table,
                type(exc).__name__,
                sqlstate,
            )
            left.append(name)
            continue
        savepoint.commit()
        validated.append(name)
    _say(
        logging.INFO,
        "validate constraints: %d validated, %d left unvalidated%s",
        len(validated),
        len(left),
        f": {', '.join(left)}" if left else "",
    )
    return validated, left


def upgrade() -> None:
    if context.is_offline_mode():
        _say(logging.INFO, "validate constraints / mask stored phones: offline (--sql) mode, skipped")
        return
    conn = op.get_bind()
    if conn.dialect.name != "postgresql":
        _say(
            logging.INFO, "validate constraints / mask stored phones: %s is not PostgreSQL, skipped", conn.dialect.name
        )
        return
    mask_stored_phones(conn)
    validate_constraints(conn)


def downgrade() -> None:
    # Nothing to undo: masking is irreversible by design (the full numbers are
    # gone) and a validated constraint is harmless to keep.
    pass
