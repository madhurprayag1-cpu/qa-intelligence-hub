"""users table; owner_user_id foreign keys on the five owner tables (gap-review S2)

Revision ID: e6f7a8b9c0d1
Revises: c4d5e6f7a8b9
Create Date: 2026-12-16 09:00:00.000000

``owner_user_id`` on bookings, healthcare_patients, fintech_accounts,
telecom_subscribers and ecommerce_orders was a loose integer: nothing stopped
a row from naming an owner that does not exist. This revision:

1. creates ``users`` (id = the demo user id, email unique, name, role,
   source 'demo' or 'legacy', created_at timestamptz default now());
2. inserts the four code-defined DEMO_USERS of app/core/auth.py (frozen copy
   below, no passwords; a test keeps it equal to the code);
3. backfills one ``source='legacy'`` user for every distinct owner_user_id in
   the five tables that has no user, so existing rows stay valid. Ids are copied
   inside one INSERT ... SELECT and never logged: the log gets counts only. No
   existing row is changed or deleted;
4. adds ``owner_user_id -> users.id`` (ON DELETE RESTRICT) on the five tables.

Safe for the code still serving during the deploy: every code path that writes
owner_user_id sets it to the authenticated user's id (token ``sub``), and
tokens are minted only for DEMO_USERS, which step 2 inserts; NULL stays
allowed. So the foreign keys are added fully validated, not NOT VALID.

PostgreSQL: the five tables are locked in SHARE ROW EXCLUSIVE mode (the lock
ADD FOREIGN KEY takes anyway; reads go on, writes wait, bounded by
lock_timeout) before the backfill, so no orphan can be written between the
backfill and the constraint. SQLite (local/test only): the foreign keys are
skipped. SQLite cannot add a constraint to an existing table without
rebuilding it, a rebuild would drop the expression index on ecommerce_orders,
and the app does not turn on SQLite foreign key enforcement anyway.

downgrade() drops the foreign keys and the table (legacy rows included; the
owner tables keep their owner_user_id values).
"""

from __future__ import annotations

import logging
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import context, op

revision: str = "e6f7a8b9c0d1"
down_revision: Union[str, Sequence[str], None] = "c4d5e6f7a8b9"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

log = logging.getLogger("alembic.runtime.migration")

USERS = "users"
OWNER_TABLES = (
    "bookings",
    "healthcare_patients",
    "fintech_accounts",
    "telecom_subscribers",
    "ecommerce_orders",
)

# Frozen copy of app/core/auth.py DEMO_USERS at revision time (no app import,
# no passwords). tests/database/test_migration_users_owner_fk.py keeps it equal.
DEMO_USERS = (
    {"id": 101, "email": "passenger@qahub.io", "name": "Alice Passenger", "role": "passenger"},
    {"id": 201, "email": "qa@qahub.io", "name": "Bob QE", "role": "qa_engineer"},
    {"id": 301, "email": "release@qahub.io", "name": "Carol Release Manager", "role": "release_manager"},
    {"id": 401, "email": "admin@qahub.io", "name": "Dave Administrator", "role": "admin"},
)

# Legacy rows get a reserved, undeliverable address (RFC 2606 .invalid).
LEGACY_EMAIL_DOMAIN = "users.invalid"


def fk_name(table: str) -> str:
    return f"fk_{table}_owner_user_id_users"


def _orphan_ids_sql() -> str:
    """Distinct owner ids in the five tables that have no user (constant SQL, no input)."""
    union = " UNION ".join(
        f"SELECT owner_user_id AS id FROM {table} WHERE owner_user_id IS NOT NULL" for table in OWNER_TABLES
    )
    return f"SELECT DISTINCT o.id FROM ({union}) o WHERE NOT EXISTS (SELECT 1 FROM {USERS} u WHERE u.id = o.id)"


def orphan_counts(bind) -> dict[str, int]:
    """{table: rows whose owner_user_id has no user}. Counts only."""
    counts = {}
    for table in OWNER_TABLES:
        counts[table] = int(
            bind.execute(
                sa.text(
                    f"SELECT count(*) FROM {table} t WHERE t.owner_user_id IS NOT NULL "  # noqa: S608 - constant SQL
                    f"AND NOT EXISTS (SELECT 1 FROM {USERS} u WHERE u.id = t.owner_user_id)"
                )
            ).scalar_one()
        )
    return counts


def backfill_sql() -> str:
    """INSERT ... SELECT of one source='legacy' user per orphan owner id (constant SQL)."""
    return (
        f"INSERT INTO {USERS} (id, email, name, role, source) "  # noqa: S608 - constant SQL
        f"SELECT o.id, 'legacy-user-' || o.id || '@{LEGACY_EMAIL_DOMAIN}', "
        "'Legacy owner ' || o.id, NULL, 'legacy' "
        f"FROM ({_orphan_ids_sql()}) o"
    )


def backfill_legacy_users(bind) -> int:
    """Insert one source='legacy' user per orphan owner id; returns how many."""
    return int(bind.execute(sa.text(backfill_sql())).rowcount or 0)


def _dialect() -> str:
    return context.get_context().dialect.name


def upgrade() -> None:
    op.create_table(
        USERS,
        sa.Column("id", sa.Integer(), autoincrement=False, nullable=False),
        sa.Column("email", sa.String(length=255), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("role", sa.String(length=30), nullable=True),
        sa.Column("source", sa.String(length=10), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("id", name="users_pkey"),
        sa.UniqueConstraint("email", name="uq_users_email"),
        sa.CheckConstraint("source IN ('demo', 'legacy')", name="ck_users_source"),
    )
    users_table = sa.table(
        USERS,
        sa.column("id", sa.Integer()),
        sa.column("email", sa.String()),
        sa.column("name", sa.String()),
        sa.column("role", sa.String()),
        sa.column("source", sa.String()),
    )
    op.bulk_insert(users_table, [{**user, "source": "demo"} for user in DEMO_USERS])

    postgres = _dialect() == "postgresql"
    if postgres:
        # Writes to the owner tables wait (bounded by lock_timeout) until commit,
        # so no orphan can appear between the backfill and the constraints.
        op.execute(sa.text(f"LOCK TABLE {', '.join(OWNER_TABLES)} IN SHARE ROW EXCLUSIVE MODE"))

    if context.is_offline_mode():
        op.execute(sa.text(backfill_sql()))
    else:
        bind = op.get_bind()
        counts = orphan_counts(bind)
        legacy = backfill_legacy_users(bind)
        log.info(
            "users: %d demo users inserted; %d legacy users backfilled for %d orphan rows (%s); "
            "no row changed or deleted",
            len(DEMO_USERS),
            legacy,
            sum(counts.values()),
            ", ".join(f"{table}={n}" for table, n in counts.items()),
        )

    if not postgres:
        log.info("users: %s has no ALTER ADD CONSTRAINT; owner foreign keys skipped", _dialect())
        return
    for table in OWNER_TABLES:
        op.create_foreign_key(fk_name(table), table, USERS, ["owner_user_id"], ["id"], ondelete="RESTRICT")


def downgrade() -> None:
    if _dialect() == "postgresql":
        for table in OWNER_TABLES:
            op.drop_constraint(fk_name(table), table, type_="foreignkey")
    op.drop_table(USERS)
