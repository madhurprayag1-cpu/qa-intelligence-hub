"""healthcare: typed UTC times and no practitioner double-booking

Revision ID: d1e2f3a4b5c6
Revises: c8d9e0f1a2b3
Create Date: 2026-12-14 00:00:00.000000

Roadmap P2-7 and gap review S3. Appointment and observation times were only
stored as the text the client sent, so overlap checks and ordering compared
strings, and nothing in the database stopped two bookings of one practitioner
in the same slot.

Expand step (this revision, safe on existing rows):

* add ``healthcare_appointments.start_at`` / ``end_at`` and
  ``healthcare_observations.effective_at`` as ``TIMESTAMP WITH TIME ZONE``
  (nullable, values in UTC);
* backfill them by parsing the old text columns. A text without an offset is
  read as UTC. A text that is not an ISO 8601 date/time, and an appointment
  whose end is before its start, is left NULL and counted in a warning: the
  migration never fails because of old data;
* index ``start_at`` (list order) and ``(patient_id, effective_at, id)`` for
  "observations of one patient, in time order"; drop the start_time text
  index, which nothing orders by any more;
* PostgreSQL only: an exclusion constraint (needs ``btree_gist``) that refuses
  two active appointments of one practitioner whose ``[start_at, end_at)``
  ranges overlap. Cancelled and entered-in-error rows, and rows whose times
  could not be parsed, are not covered. An exclusion constraint cannot be
  added NOT VALID, so the migration first looks for overlaps among existing
  rows; if it finds any, it logs how many and does not add the constraint
  (the app still refuses new overlaps in the router). Resolve the overlaps,
  then add the constraint with the SQL in ``_EXCLUDE_SQL``.

The old text columns ``start_time`` / ``end_time`` / ``effective_date_time``
stay and are still written: the API returns times exactly as the client sent
them (same string, same offset), which a timestamp column cannot reproduce,
and code from the previous release keeps working during a deploy.

``btree_gist`` is a trusted extension (PostgreSQL 13+), so the database owner
role can create it, including on Neon, without superuser rights.
"""

import logging
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


revision: str = "d1e2f3a4b5c6"
down_revision: Union[str, Sequence[str], None] = "c8d9e0f1a2b3"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

logger = logging.getLogger("alembic.runtime.migration")

APPOINTMENTS = "healthcare_appointments"
OBSERVATIONS = "healthcare_observations"
EXCLUDE_NAME = "ex_healthcare_appointments_practitioner_no_overlap"
# Statuses that free the practitioner's slot (the router skips the same ones).
FREE_STATUSES = ("cancelled", "entered-in-error")
_EXCLUDE_SQL = (
    f"ALTER TABLE {APPOINTMENTS} ADD CONSTRAINT {EXCLUDE_NAME} "
    "EXCLUDE USING gist (practitioner_ref WITH =, tstzrange(start_at, end_at, '[)') WITH &&) "
    "WHERE (start_at IS NOT NULL AND end_at IS NOT NULL "
    "AND status NOT IN ('cancelled', 'entered-in-error'))"
)
# A text the cast may read: an ISO 8601 date, optionally with a time and offset.
# The regex keeps out words PostgreSQL would also accept ('now', 'today', ...).
_ISO_REGEX = r"^\s*\d{4}-\d{2}-\d{2}([T ]\d{2}:\d{2}(:\d{2}(\.\d+)?)?)?\s*(Z|z|[+-]\d{2}(:?\d{2})?)?\s*$"


def _add_columns() -> None:
    with op.batch_alter_table(APPOINTMENTS) as batch_op:
        batch_op.add_column(sa.Column("start_at", sa.DateTime(timezone=True), nullable=True))
        batch_op.add_column(sa.Column("end_at", sa.DateTime(timezone=True), nullable=True))
    with op.batch_alter_table(OBSERVATIONS) as batch_op:
        batch_op.add_column(sa.Column("effective_at", sa.DateTime(timezone=True), nullable=True))


def _backfill_postgresql(bind) -> None:
    # Text without an offset is UTC; only for this transaction.
    bind.execute(sa.text("SET LOCAL TimeZone = 'UTC'"))
    # Returns NULL instead of failing for a text that matches the regex but is
    # still not a real time (for example 2026-13-45).
    bind.execute(
        sa.text(
            """
            CREATE FUNCTION pg_temp.qahub_try_timestamptz(value text) RETURNS timestamptz
            LANGUAGE plpgsql STABLE AS $$
            BEGIN
                IF value IS NULL OR value !~ :iso THEN
                    RETURN NULL;
                END IF;
                RETURN value::timestamptz;
            EXCEPTION WHEN others THEN
                RETURN NULL;
            END;
            $$
            """.replace(":iso", "'" + _ISO_REGEX.replace("'", "''") + "'")
        )
    )
    bind.execute(
        sa.text(
            f"UPDATE {APPOINTMENTS} SET "
            "start_at = pg_temp.qahub_try_timestamptz(start_time), "
            "end_at = pg_temp.qahub_try_timestamptz(end_time)"
        )
    )
    bind.execute(
        sa.text(f"UPDATE {OBSERVATIONS} SET effective_at = pg_temp.qahub_try_timestamptz(effective_date_time)")
    )
    bind.execute(sa.text("DROP FUNCTION pg_temp.qahub_try_timestamptz(text)"))


def _backfill_sqlite(bind) -> None:
    # Local runs and tests only: parse in Python, the same way the router does.
    from datetime import datetime, timezone

    def parse(value):
        if not isinstance(value, str) or not value.strip():
            return None
        try:
            parsed = datetime.fromisoformat(value.strip())
        except ValueError:
            return None
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc)

    appointments = sa.table(
        APPOINTMENTS,
        sa.column("id", sa.String),
        sa.column("start_time", sa.String),
        sa.column("end_time", sa.String),
        sa.column("start_at", sa.DateTime(timezone=True)),
        sa.column("end_at", sa.DateTime(timezone=True)),
    )
    for row in bind.execute(sa.select(appointments.c.id, appointments.c.start_time, appointments.c.end_time)):
        bind.execute(
            appointments.update()
            .where(appointments.c.id == row.id)
            .values(start_at=parse(row.start_time), end_at=parse(row.end_time))
        )
    observations = sa.table(
        OBSERVATIONS,
        sa.column("id", sa.String),
        sa.column("effective_date_time", sa.String),
        sa.column("effective_at", sa.DateTime(timezone=True)),
    )
    for row in bind.execute(sa.select(observations.c.id, observations.c.effective_date_time)):
        bind.execute(
            observations.update()
            .where(observations.c.id == row.id)
            .values(effective_at=parse(row.effective_date_time))
        )


def _null_reversed_ranges_and_report(bind) -> None:
    # An end before its start is not a time range: treat both times as unreadable.
    reversed_rows = bind.execute(
        sa.text(
            f"UPDATE {APPOINTMENTS} SET start_at = NULL, end_at = NULL "
            "WHERE start_at IS NOT NULL AND end_at IS NOT NULL AND end_at < start_at"
        )
    ).rowcount
    bad_appointments = bind.execute(
        sa.text(f"SELECT count(*) FROM {APPOINTMENTS} WHERE start_at IS NULL OR end_at IS NULL")
    ).scalar()
    bad_observations = bind.execute(
        sa.text(f"SELECT count(*) FROM {OBSERVATIONS} WHERE effective_at IS NULL")
    ).scalar()
    if bad_appointments or bad_observations:
        # Counts stay out of the log: they come from clinical tables, and
        # CodeQL treats them as private data. The query below gives them.
        logger.warning(
            "healthcare typed times: some appointments or observations have a time that is not "
            "ISO 8601 (or an end before its start); their typed columns are left NULL. Count them with: "
            "SELECT count(*) FROM healthcare_appointments WHERE start_at IS NULL OR end_at IS NULL"
        )


def _overlapping_appointments(bind) -> int:
    """Active appointments that overlap an earlier one of the same practitioner."""
    return bind.execute(
        sa.text(
            f"""
            SELECT count(*) FROM (
                SELECT start_at,
                       max(end_at) OVER (
                           PARTITION BY practitioner_ref ORDER BY start_at, id
                           ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING
                       ) AS previous_end
                FROM {APPOINTMENTS}
                WHERE start_at IS NOT NULL AND end_at IS NOT NULL
                  AND end_at > start_at
                  AND status NOT IN ('cancelled', 'entered-in-error')
            ) ranked
            WHERE previous_end > start_at
            """
        )
    ).scalar()


def upgrade() -> None:
    bind = op.get_bind()
    is_postgresql = bind.dialect.name == "postgresql"

    _add_columns()
    if is_postgresql:
        _backfill_postgresql(bind)
    else:
        _backfill_sqlite(bind)
    _null_reversed_ranges_and_report(bind)

    op.drop_index("ix_healthcare_appointments_start_time", table_name=APPOINTMENTS)
    op.create_index("ix_healthcare_appointments_start_at", APPOINTMENTS, ["start_at"])
    op.create_index(
        "ix_healthcare_observations_patient_id_effective_at",
        OBSERVATIONS,
        ["patient_id", "effective_at", "id"],
    )

    if not is_postgresql:
        return
    overlaps = _overlapping_appointments(bind)
    if overlaps:
        logger.warning(
            "healthcare typed times: existing appointments overlap another booking of the same "
            "practitioner, so the no-double-booking constraint was NOT added. Resolve the overlaps, "
            "then add it with the SQL in _EXCLUDE_SQL of migration d1e2f3a4b5c6."
        )
        return
    bind.execute(sa.text("CREATE EXTENSION IF NOT EXISTS btree_gist"))
    bind.execute(sa.text(_EXCLUDE_SQL))


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        # The btree_gist extension is left installed: other objects may use it.
        bind.execute(sa.text(f"ALTER TABLE {APPOINTMENTS} DROP CONSTRAINT IF EXISTS {EXCLUDE_NAME}"))
    op.drop_index("ix_healthcare_observations_patient_id_effective_at", table_name=OBSERVATIONS)
    op.drop_index("ix_healthcare_appointments_start_at", table_name=APPOINTMENTS)
    op.create_index("ix_healthcare_appointments_start_time", APPOINTMENTS, ["start_time"])
    with op.batch_alter_table(OBSERVATIONS) as batch_op:
        batch_op.drop_column("effective_at")
    with op.batch_alter_table(APPOINTMENTS) as batch_op:
        batch_op.drop_column("end_at")
        batch_op.drop_column("start_at")
