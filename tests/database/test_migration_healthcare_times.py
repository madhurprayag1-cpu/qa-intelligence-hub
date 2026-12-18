"""Migration d1e2f3a4b5c6: typed healthcare times backfilled from the old text.

Builds a database at the revision before (c8d9e0f1a2b3), writes rows whose
time texts are good, offset-less, offset-carrying, impossible and plain words,
upgrades to d1e2f3a4b5c6 and checks:

* good texts become the right UTC timestamp, the text itself is untouched;
* a bad text (and an appointment that ends before it starts) leaves the
  typed column NULL, is counted in a warning, and never fails the migration;
* on PostgreSQL the practitioner exclusion constraint is added when old rows
  do not overlap, and left out (with a warning, not a failure) when they do;
* downgrading removes the typed columns and keeps every row and its text.

The SQLite cases always run (a scratch file). The PostgreSQL cases create a
scratch database, so like the round-trip and volume tests they are defined
only on a local/CI PostgreSQL server, never skipped.
"""

import logging
from datetime import datetime, timezone

import pytest
from alembic import command
from sqlalchemy import create_engine, inspect, text

from app.core.config import settings
from tests.helpers.migrations import (
    migration_config as _alembic_config,
    scratch_database_allowed,
    scratch_postgres_database,
)

PREVIOUS = "c8d9e0f1a2b3"
REVISION = "d1e2f3a4b5c6"
EXCLUDE_NAME = "ex_healthcare_appointments_practitioner_no_overlap"

UTC = timezone.utc
# (id, practitioner, start text, end text, expected start_at, expected end_at)
APPOINTMENTS = [
    (
        "APT-Z",
        "Practitioner/A",
        "2026-01-01T09:00:00Z",
        "2026-01-01T09:30:00Z",
        datetime(2026, 1, 1, 9, 0, tzinfo=UTC),
        datetime(2026, 1, 1, 9, 30, tzinfo=UTC),
    ),
    (
        "APT-NAIVE",
        "Practitioner/A",
        "2026-01-01T10:00:00",
        "2026-01-01T10:30:00",
        datetime(2026, 1, 1, 10, 0, tzinfo=UTC),
        datetime(2026, 1, 1, 10, 30, tzinfo=UTC),
    ),
    (
        "APT-OFFSET",
        "Practitioner/A",
        "2026-01-01T16:30:00+05:30",
        "2026-01-01T17:00:00+05:30",
        datetime(2026, 1, 1, 11, 0, tzinfo=UTC),
        datetime(2026, 1, 1, 11, 30, tzinfo=UTC),
    ),
    (
        "APT-WORDS",
        "Practitioner/A",
        "next tuesday",
        "2026-01-01T12:30:00Z",
        None,
        datetime(2026, 1, 1, 12, 30, tzinfo=UTC),
    ),
    ("APT-IMPOSSIBLE", "Practitioner/A", "2026-13-45T09:00:00Z", "2026-13-45T09:30:00Z", None, None),
    ("APT-REVERSED", "Practitioner/A", "2026-01-01T15:00:00Z", "2026-01-01T14:00:00Z", None, None),
]
# (id, effective text, expected effective_at)
OBSERVATIONS = [
    ("OBS-Z", "2026-01-01T08:00:00.250Z", datetime(2026, 1, 1, 8, 0, 0, 250000, tzinfo=UTC)),
    ("OBS-DATE", "2026-01-02", datetime(2026, 1, 2, tzinfo=UTC)),
    ("OBS-NOW", "now", None),  # PostgreSQL would read 'now'; the migration must not
    ("OBS-PARTIAL", "2026-05", None),
]


def _insert_rows(url: str, overlapping: bool = False) -> None:
    engine = create_engine(url)
    try:
        with engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO healthcare_patients (id, family_name, given_names, gender, birth_date, active) "
                    "VALUES ('PAT-1', 'Backfill', '[\"T\"]', 'unknown', '1990-01-01', true)"
                )
            )
            rows = list(APPOINTMENTS)
            if overlapping:
                rows.append(("APT-CLASH", "Practitioner/A", "2026-01-01T09:15:00Z", "2026-01-01T09:45:00Z", None, None))
            for appt_id, practitioner, start, end, *_ in rows:
                conn.execute(
                    text(
                        "INSERT INTO healthcare_appointments "
                        "(id, patient_id, practitioner_ref, start_time, end_time, status) "
                        "VALUES (:id, 'PAT-1', :p, :s, :e, 'booked')"
                    ),
                    {"id": appt_id, "p": practitioner, "s": start, "e": end},
                )
            for obs_id, effective, _ in OBSERVATIONS:
                conn.execute(
                    text(
                        "INSERT INTO healthcare_observations "
                        "(id, patient_id, loinc_code, display_name, status, effective_date_time) "
                        "VALUES (:id, 'PAT-1', '8867-4', 'Heart rate', 'final', :t)"
                    ),
                    {"id": obs_id, "t": effective},
                )
    finally:
        engine.dispose()


def _as_utc(value):
    if value is None:
        return None
    if isinstance(value, str):  # SQLite through a plain text() query
        value = datetime.fromisoformat(value)
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def _check_backfill(url: str) -> None:
    engine = create_engine(url)
    try:
        with engine.connect() as conn:
            got = {
                r.id: (r.start_time, r.end_time, _as_utc(r.start_at), _as_utc(r.end_at))
                for r in conn.execute(
                    text("SELECT id, start_time, end_time, start_at, end_at FROM healthcare_appointments")
                )
            }
            for appt_id, _, start, end, start_at, end_at in APPOINTMENTS:
                assert got[appt_id] == (start, end, start_at, end_at), appt_id
            observations = {
                r.id: (r.effective_date_time, _as_utc(r.effective_at))
                for r in conn.execute(text("SELECT id, effective_date_time, effective_at FROM healthcare_observations"))
            }
            for obs_id, effective, effective_at in OBSERVATIONS:
                assert observations[obs_id] == (effective, effective_at), obs_id
            indexes = {i["name"] for i in inspect(conn).get_indexes("healthcare_observations")}
            assert "ix_healthcare_observations_patient_id_effective_at" in indexes
    finally:
        engine.dispose()


def _warnings(caplog) -> list:
    return [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]


def _run_backfill_and_round_trip(url: str, monkeypatch, caplog) -> None:
    monkeypatch.setattr(settings, "database_url", url)
    config = _alembic_config()
    command.upgrade(config, PREVIOUS)
    _insert_rows(url)

    caplog.set_level(logging.WARNING, logger="alembic.runtime.migration")
    command.upgrade(config, REVISION)
    _check_backfill(url)
    # 3 appointments (words, impossible, reversed) and 2 observations (now, partial)
    # are left NULL (checked above). The warning names no counts: they come from
    # clinical tables and CodeQL treats them as private data in a log.
    warnings = _warnings(caplog)
    assert any("not ISO 8601" in m and "left NULL" in m for m in warnings), warnings

    command.downgrade(config, PREVIOUS)
    engine = create_engine(url)
    try:
        with engine.connect() as conn:
            columns = {c["name"] for c in inspect(conn).get_columns("healthcare_appointments")}
            assert not {"start_at", "end_at"} & columns
            texts = dict(conn.execute(text("SELECT id, start_time FROM healthcare_appointments")).all())
            assert texts == {a[0]: a[2] for a in APPOINTMENTS}
            assert conn.execute(text("SELECT count(*) FROM healthcare_observations")).scalar() == len(OBSERVATIONS)
    finally:
        engine.dispose()
    command.upgrade(config, REVISION)
    _check_backfill(url)


def test_backfill_on_sqlite_parses_good_times_and_leaves_bad_ones_null(tmp_path, monkeypatch, caplog):
    _run_backfill_and_round_trip(f"sqlite:///{tmp_path / 'backfill.db'}", monkeypatch, caplog)


if scratch_database_allowed():

    @pytest.fixture()
    def scratch_postgres():
        with scratch_postgres_database("hctimes") as url:
            yield url

    def _constraints(url: str) -> set:
        engine = create_engine(url)
        try:
            with engine.connect() as conn:
                return set(
                    conn.execute(
                        text("SELECT conname FROM pg_constraint WHERE conrelid = 'healthcare_appointments'::regclass")
                    ).scalars()
                )
        finally:
            engine.dispose()

    def test_backfill_on_postgres_parses_good_times_and_leaves_bad_ones_null(scratch_postgres, monkeypatch, caplog):
        _run_backfill_and_round_trip(scratch_postgres, monkeypatch, caplog)
        # Old rows do not overlap, so the database guard is in place.
        assert EXCLUDE_NAME in _constraints(scratch_postgres)

    def test_existing_overlaps_skip_the_constraint_instead_of_failing(scratch_postgres, monkeypatch, caplog):
        monkeypatch.setattr(settings, "database_url", scratch_postgres)
        config = _alembic_config()
        command.upgrade(config, PREVIOUS)
        _insert_rows(scratch_postgres, overlapping=True)

        caplog.set_level(logging.WARNING, logger="alembic.runtime.migration")
        command.upgrade(config, REVISION)

        assert EXCLUDE_NAME not in _constraints(scratch_postgres)
        assert any("overlap another booking" in m and "NOT added" in m for m in _warnings(caplog)), _warnings(caplog)
        command.downgrade(config, PREVIOUS)  # DROP CONSTRAINT IF EXISTS: no failure
