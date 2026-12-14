"""fintech_accounts: CHECK (balance >= 0)

Revision ID: a7c8d9e0f1b2
Revises: b5c6d7e8f9a0
Create Date: 2026-12-14 00:00:00.000000

A transfer must never leave an account overdrawn (roadmap P1-3). The router
already locks both accounts and refuses an overdraft; this constraint makes the
database refuse one too, whatever code path writes the row.

On PostgreSQL the constraint is added NOT VALID: existing rows are neither
rewritten nor checked, so the migration cannot fail or lock the table for a
full scan because of old data. Every new INSERT and UPDATE is checked. Run
``ALTER TABLE fintech_accounts VALIDATE CONSTRAINT
ck_fintech_accounts_balance_non_negative`` later, once old rows are confirmed
clean (that is a separate, owner-approved step).

SQLite (local runs and tests only) has no ALTER TABLE ... ADD CONSTRAINT and
no NOT VALID, so batch mode recreates the table with the constraint.
"""

from typing import Sequence, Union

from alembic import op


revision: str = "a7c8d9e0f1b2"
down_revision: Union[str, Sequence[str], None] = "b5c6d7e8f9a0"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_TABLE = "fintech_accounts"
_NAME = "ck_fintech_accounts_balance_non_negative"
_CONDITION = "balance >= 0"


def upgrade() -> None:
    if op.get_bind().dialect.name == "postgresql":
        op.execute(f"ALTER TABLE {_TABLE} ADD CONSTRAINT {_NAME} CHECK ({_CONDITION}) NOT VALID")
        return
    with op.batch_alter_table(_TABLE) as batch_op:
        batch_op.create_check_constraint(_NAME, _CONDITION)


def downgrade() -> None:
    if op.get_bind().dialect.name == "postgresql":
        op.execute(f"ALTER TABLE {_TABLE} DROP CONSTRAINT IF EXISTS {_NAME}")
        return
    with op.batch_alter_table(_TABLE) as batch_op:
        batch_op.drop_constraint(_NAME, type_="check")
