"""timestamps: naive timestamp columns become timestamptz (UTC instants kept)

Revision ID: d5e6f7a8b9c0
Revises: f7a8b9c0d1e2
Create Date: 2026-12-15 23:00:00.000000

Roadmap P2-7, phase 2 ("expand/contract move to timestamptz"). Every
timestamp column that is still ``timestamp without time zone`` (25 columns
in 20 tables, listed in ``COLUMNS``) becomes ``timestamp with time zone``:

    ALTER TABLE <table>
        ALTER COLUMN <column> TYPE timestamptz USING <column> AT TIME ZONE 'UTC',
        ...

The app has always written these columns in UTC (``datetime.utcnow()``, and
since phase 1 ``app.core.timeutil.utc_now()`` in a session pinned to UTC), so
``AT TIME ZONE 'UTC'`` reads each stored wall time as a UTC instant: every
value keeps exactly the instant it meant, whatever the session time zone of
the migration is. NULLs stay NULL. Column defaults (``now()``), indexes and the
flights unique constraint are kept; PostgreSQL rebuilds them on the new type.
The columns that are already timestamptz (healthcare ``effective_at``,
``start_at``, ``end_at`` and ``users.created_at``) are not touched.

Code compatibility: phase 1 (the commit that added app/core/timeutil.py) reads
both naive and aware values and keeps the API's text byte-identical (naive
ISO 8601, no offset). It MUST be live in production before this revision
runs, because the nightly deploy migrates before it promotes, so the code
already serving reads the converted columns for a few minutes. Code from
before phase 1 would answer ``...+00:00`` for these fields in that window.

Locks and duration: changing a column's type this way REWRITES the table and
rebuilds its indexes under an ACCESS EXCLUSIVE lock (no reads or writes on
that table) held until the migration transaction commits; vercel_migrate.py
runs the whole upgrade in one transaction. Each table is altered by one
statement (all of its columns at once), so it is rewritten once. Tables are
taken in a fixed order; ``lock_timeout`` (10s, vercel_migrate.py) bounds the
wait for each table lock and ``statement_timeout`` (300s) each ALTER
statement (PostgreSQL applies both per lock wait / per statement, not to the
whole upgrade), so a busy table or a runaway rewrite makes the deploy fail
and roll back instead of blocking traffic. The
duration grows with row count: tests/database/test_migration_volume.py runs
it at tens of thousands of rows within its budget; at today's production
volume it takes seconds. Run it in the nightly window.

SQLite (local/test only) has no timestamptz: DateTime(timezone=True) stores
the same text there, so the revision does nothing on SQLite.

downgrade() converts back the same way (``USING <column> AT TIME ZONE 'UTC'``
turns each instant into its UTC wall time), with the same lock profile.
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op

revision: str = "d5e6f7a8b9c0"
down_revision: Union[str, Sequence[str], None] = "f7a8b9c0d1e2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# Frozen list (no app import): every naive timestamp column at f7a8b9c0d1e2
# (users.created_at, added by e6f7a8b9c0d1, is already timestamptz; the
# rate_limit_counters table, f7a8b9c0d1e2, has no timestamp column).
COLUMNS: dict[str, tuple[str, ...]] = {
    "airlines": ("created_at",),
    "airports": ("created_at",),
    "bookings": ("created_at",),
    "ecommerce_orders": ("created_at",),
    "ecommerce_products": ("created_at",),
    "ecommerce_returns": ("created_at",),
    "fintech_accounts": ("created_at",),
    "fintech_transactions": ("created_at",),
    "flights": ("arrival_time", "created_at", "departure_time"),
    "healthcare_appointments": ("created_at",),
    "healthcare_observations": ("created_at",),
    "healthcare_patients": ("created_at",),
    "payments": ("created_at", "updated_at"),
    "production_incidents": ("created_at", "resolved_at"),
    "production_observations": ("created_at",),
    "quality_gate_runs": ("created_at",),
    "rag_document_chunks": ("created_at",),
    "requirement_traces": ("created_at", "updated_at"),
    "telecom_cdrs": ("created_at",),
    "telecom_subscribers": ("created_at",),
}


def alter_statements(target_type: str) -> list[str]:
    """One ALTER TABLE per table converting all its listed columns to ``target_type``."""
    statements = []
    for table, columns in COLUMNS.items():
        clauses = ",\n    ".join(
            f"ALTER COLUMN {column} TYPE {target_type} USING {column} AT TIME ZONE 'UTC'" for column in columns
        )
        statements.append(f"ALTER TABLE {table}\n    {clauses}")
    return statements


def _run(target_type: str) -> None:
    if op.get_bind().dialect.name != "postgresql":
        return
    for statement in alter_statements(target_type):
        op.execute(statement)


def upgrade() -> None:
    _run("timestamptz")


def downgrade() -> None:
    _run("timestamp")
