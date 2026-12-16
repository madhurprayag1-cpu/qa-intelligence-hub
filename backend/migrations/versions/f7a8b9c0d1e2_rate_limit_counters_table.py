"""rate_limit_counters: shared fixed-window counters for app-level rate limits (wave 21, RL1)

Revision ID: f7a8b9c0d1e2
Revises: e6f7a8b9c0d1
Create Date: 2026-12-16 12:00:00.000000

Creates one new, empty table used by app/core/rate_limit.py so that the
/ai/* (20/min) and POST /qa/* (30/min) budgets per client hold across Vercel
serverless instances:

    rate_limit_counters(bucket, client_key, window_start, request_count)
    PRIMARY KEY (bucket, client_key, window_start)

``client_key`` is an HMAC-SHA256 of the client IP (never the IP itself);
``window_start`` is whole Unix epoch seconds. No existing table or row is
touched. Until this runs, the limiter falls back to its in-process store.

downgrade() drops the table (only short-lived counters are lost).
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "f7a8b9c0d1e2"
down_revision: Union[str, Sequence[str], None] = "e6f7a8b9c0d1"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TABLE = "rate_limit_counters"


def upgrade() -> None:
    op.create_table(
        TABLE,
        sa.Column("bucket", sa.String(length=64), nullable=False),
        sa.Column("client_key", sa.String(length=64), nullable=False),
        sa.Column("window_start", sa.BigInteger(), autoincrement=False, nullable=False),
        sa.Column("request_count", sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint("bucket", "client_key", "window_start", name="pk_rate_limit_counters"),
    )
    op.create_index("ix_rate_limit_counters_window_start", TABLE, ["window_start"])


def downgrade() -> None:
    op.drop_index("ix_rate_limit_counters_window_start", table_name=TABLE)
    op.drop_table(TABLE)
