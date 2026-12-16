"""Migration d5e6f7a8b9c0: naive timestamp columns become timestamptz (roadmap P2-7, phase 2).

These tests check that:

* the revision converts exactly the columns that are naive at f7a8b9c0d1e2
  (its frozen list matches the schema, and the models now declare every
  DateTime column with ``timezone=True``);
* upgrade, through the production path (vercel_migrate.upgrade_with_guards),
  keeps every stored value as the same UTC instant, NULLs included, on a
  server whose default time zone is not UTC (America/New_York), and leaves
  the three healthcare columns that already were timestamptz alone;
* downgrade gives back the original naive values exactly, and upgrade again
  works;
* indexes, the flights unique constraint and the ``now()`` defaults survive.

The API side (byte-identical JSON before and after) is checked in
tests/database/test_timestamp_dual_schema.py.

Migration tests run on a throwaway local PostgreSQL database when the suite
uses PostgreSQL (CI), otherwise on a throwaway SQLite file, where the revision
does nothing (SQLite has no timestamptz).
"""

from __future__ import annotations

import importlib.util
import uuid
from datetime import datetime

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import DateTime, create_engine, inspect, text
from sqlalchemy.engine import make_url

import app.models  # noqa: F401  (registers every table on Base.metadata)
from app.core.config import settings
from app.core.timeutil import UTC, to_aware
from app.db.database import Base, engine
from tests.database.test_migration_roundtrip import MIGRATIONS_DIR, _scratch_database_allowed
from vercel_migrate import upgrade_with_guards

REVISION = "d5e6f7a8b9c0"
PREVIOUS = "f7a8b9c0d1e2"
MIGRATION_FILE = MIGRATIONS_DIR / "versions" / f"{REVISION}_timestamps_to_timestamptz.py"
SERVER_TIME_ZONE = "America/New_York"
ALREADY_AWARE = {
    ("healthcare_observations", "effective_at"),
    ("healthcare_appointments", "start_at"),
    ("healthcare_appointments", "end_at"),
    ("users", "created_at"),  # created as timestamptz by e6f7a8b9c0d1
}
STAMP = datetime(2026, 3, 4, 5, 6, 7, 123456)
LATE = datetime(2026, 12, 31, 23, 59, 59, 999999)


def _load_migration():
    spec = importlib.util.spec_from_file_location("timestamptz_migration", MIGRATION_FILE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


migration = _load_migration()
MIGRATED = {(table, column) for table, columns in migration.COLUMNS.items() for column in columns}


@pytest.fixture()
def scratch_url(monkeypatch, tmp_path):
    """Empty database (default zone America/New_York on PostgreSQL); Alembic's env.py reads settings.database_url."""
    if engine.dialect.name != "postgresql":
        url = f"sqlite:///{tmp_path / 'timestamptz.db'}"
        monkeypatch.setattr(settings, "database_url", url)
        yield url
        return
    assert _scratch_database_allowed(), "refusing to create a scratch database on a non-local server"
    base_url = make_url(settings.database_url)
    name = f"{base_url.database}_tstz_{uuid.uuid4().hex[:8]}"
    admin = create_engine(base_url, isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(text(f'CREATE DATABASE "{name}"'))
        conn.execute(text(f"ALTER DATABASE \"{name}\" SET timezone TO '{SERVER_TIME_ZONE}'"))
    url = base_url.set(database=name).render_as_string(hide_password=False)
    monkeypatch.setattr(settings, "database_url", url)
    try:
        yield url
    finally:
        with admin.connect() as conn:
            conn.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
        admin.dispose()


@pytest.fixture()
def alembic_config():
    config = Config()
    config.set_main_option("script_location", str(MIGRATIONS_DIR))
    return config


def _query(url: str, sql: str, params: dict | None = None) -> list:
    eng = create_engine(url)
    try:
        with eng.connect() as conn:
            return [tuple(row) for row in conn.execute(text(sql), params or {})]
    finally:
        eng.dispose()


def _revision(url: str) -> list:
    return [row[0] for row in _query(url, "SELECT version_num FROM alembic_version")]


def _column_types(url: str) -> dict[tuple[str, str], str]:
    rows = _query(
        url,
        "SELECT table_name, column_name, data_type FROM information_schema.columns "
        "WHERE table_schema = 'public' AND data_type LIKE 'timestamp%'",
    )
    return {(table, column): data_type for table, column, data_type in rows}


def _insert_rows(url: str) -> None:
    """Rows with known UTC wall times (microseconds, a year end, NULLs) at the previous revision."""
    eng = create_engine(url)
    try:
        with eng.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO quality_gate_runs (run_id, policy_name, passed, status, pass_rate, failure_rate, "
                    "total_tests, passed_tests, failed_tests, skipped_tests, critical_defects, contract_failures, "
                    "security_vulnerabilities, created_at) VALUES "
                    "('RUN-TZ-1', 'PRODUCTION_STRICT', true, 'PASSED', 100, 0, 1, 1, 0, 0, 0, 0, 0, :a), "
                    "('RUN-TZ-2', 'PRODUCTION_STRICT', true, 'PASSED', 100, 0, 1, 1, 0, 0, 0, 0, 0, :b)"
                ),
                {"a": STAMP, "b": LATE},
            )
            conn.execute(
                text(
                    "INSERT INTO production_incidents (incident_id, severity, status, summary, evidence, created_at, "
                    "resolved_at) VALUES ('INC-TZ-1', 'LOW', 'RESOLVED', 'resolved', '{}', :a, :b), "
                    "('INC-TZ-2', 'LOW', 'OPEN', 'open', '{}', :b, NULL)"
                ),
                {"a": STAMP, "b": LATE},
            )
            conn.execute(
                text(
                    "INSERT INTO requirement_traces (requirement_id, requirement, impacted_components, "
                    "acceptance_criteria, test_scenarios, created_at, updated_at) "
                    "VALUES ('REQ-TZ-1', 'kept', '[]', '[]', '[]', :a, :b)"
                ),
                {"a": STAMP, "b": LATE},
            )
            conn.execute(
                text(
                    "INSERT INTO healthcare_patients (id, family_name, given_names, gender, birth_date, created_at) "
                    "VALUES ('PAT-TZ-1', 'Zone', '[\"Test\"]', 'unknown', '1980-01-01', :a)"
                ),
                {"a": STAMP},
            )
            conn.execute(
                text(
                    "INSERT INTO healthcare_appointments (id, patient_id, practitioner_ref, start_time, end_time, "
                    "start_at, end_at, created_at) VALUES ('APT-TZ-1', 'PAT-TZ-1', 'Practitioner/TZ', "
                    "'2026-05-01T09:00:00Z', '2026-05-01T09:30:00Z', :s, :e, :a)"
                ),
                {"s": datetime(2026, 5, 1, 9, 0, tzinfo=UTC), "e": datetime(2026, 5, 1, 9, 30, tzinfo=UTC), "a": STAMP},
            )
    finally:
        eng.dispose()


def _fingerprint(url: str, as_utc_wall_time: bool) -> dict[tuple[str, str], tuple]:
    """Per migrated column: (row count, NULL count, every value as UTC wall-time text, sorted)."""
    result = {}
    for table, column in sorted(MIGRATED):
        expr = f"({column} AT TIME ZONE 'UTC')" if as_utc_wall_time else column
        [row] = _query(
            url,
            f"SELECT count(*), count(*) - count({column}), "
            f"coalesce(string_agg({expr}::text, ',' ORDER BY {expr}), '') FROM {table}",
        )
        result[(table, column)] = row
    return result


def _aware_columns_fingerprint(url: str) -> list:
    return _query(url, "SELECT id, start_at, end_at FROM healthcare_appointments ORDER BY id")


def test_migration_chain_and_file():
    assert migration.revision == REVISION
    assert migration.down_revision == PREVIOUS
    assert len(MIGRATED) == 25
    assert not MIGRATED & ALREADY_AWARE


def test_models_declare_every_datetime_column_with_a_time_zone():
    naive = [
        f"{table.name}.{column.name}"
        for table in Base.metadata.sorted_tables
        for column in table.columns
        if isinstance(column.type, DateTime) and not column.type.timezone
    ]
    assert naive == []
    declared = {
        (table.name, column.name)
        for table in Base.metadata.sorted_tables
        for column in table.columns
        if isinstance(column.type, DateTime)
    }
    assert declared == MIGRATED | ALREADY_AWARE


def test_statements_convert_each_table_once_with_an_explicit_utc():
    up = migration.alter_statements("timestamptz")
    assert len(up) == len(migration.COLUMNS)
    flights = next(s for s in up if s.startswith("ALTER TABLE flights\n"))
    for column in ("arrival_time", "created_at", "departure_time"):
        assert f"ALTER COLUMN {column} TYPE timestamptz USING {column} AT TIME ZONE 'UTC'" in flights
    down = migration.alter_statements("timestamp")
    assert all("TYPE timestamp USING" in s and "timestamptz" not in s for s in down)


def test_upgrade_keeps_instants_and_downgrade_restores_values(scratch_url, alembic_config, capsys):
    command.upgrade(alembic_config, PREVIOUS)
    _insert_rows(scratch_url)
    postgres = make_url(scratch_url).get_backend_name() == "postgresql"

    if postgres:
        before_types = _column_types(scratch_url)
        # The frozen list is exactly the naive columns of the previous revision.
        assert {key for key, kind in before_types.items() if kind == "timestamp without time zone"} == MIGRATED
        assert {key for key, kind in before_types.items() if kind == "timestamp with time zone"} == ALREADY_AWARE
        before = _fingerprint(scratch_url, as_utc_wall_time=False)
    aware_before = _aware_columns_fingerprint(scratch_url)
    rows_before = _query(scratch_url, "SELECT run_id, created_at FROM quality_gate_runs ORDER BY run_id")

    assert upgrade_with_guards(scratch_url, log=lambda _m: None) == REVISION
    assert _revision(scratch_url) == [REVISION]

    if postgres:
        after_types = _column_types(scratch_url)
        assert {
            key for key, kind in after_types.items() if kind == "timestamp with time zone"
        } == MIGRATED | ALREADY_AWARE
        # Same instants: read back as UTC wall times they are the stored values, one for one.
        assert _fingerprint(scratch_url, as_utc_wall_time=True) == before
        # Through the driver: aware values, equal to the old naive ones read as UTC, in a +/-05:00 session.
        for (run_id, old), (run_id_after, new) in zip(
            rows_before, _query(scratch_url, "SELECT run_id, created_at FROM quality_gate_runs ORDER BY run_id")
        ):
            assert run_id == run_id_after
            assert new.tzinfo is not None and old.tzinfo is None
            assert to_aware(new) == to_aware(old)
        assert _query(scratch_url, "SELECT resolved_at FROM production_incidents WHERE incident_id = 'INC-TZ-2'") == [
            (None,)
        ]
    assert _aware_columns_fingerprint(scratch_url) == aware_before

    command.downgrade(alembic_config, PREVIOUS)
    assert _revision(scratch_url) == [PREVIOUS]
    if postgres:
        assert _column_types(scratch_url) == before_types
        assert _fingerprint(scratch_url, as_utc_wall_time=False) == before
    assert _query(scratch_url, "SELECT run_id, created_at FROM quality_gate_runs ORDER BY run_id") == rows_before
    assert _aware_columns_fingerprint(scratch_url) == aware_before

    command.upgrade(alembic_config, REVISION)
    assert _revision(scratch_url) == [REVISION]
    if postgres:
        assert _fingerprint(scratch_url, as_utc_wall_time=True) == before


def test_indexes_constraints_and_defaults_survive(scratch_url, alembic_config):
    command.upgrade(alembic_config, PREVIOUS)
    eng = create_engine(scratch_url)
    try:

        def shape():
            insp = inspect(eng)
            indexes = {
                t: sorted((ix["name"], tuple(ix["column_names"])) for ix in insp.get_indexes(t))
                for t in migration.COLUMNS
            }
            uniques = {
                t: sorted((u["name"], tuple(u["column_names"])) for u in insp.get_unique_constraints(t))
                for t in migration.COLUMNS
            }
            defaults = {
                (t, c["name"]): c.get("default")
                for t in migration.COLUMNS
                for c in insp.get_columns(t)
                if c["name"] in migration.COLUMNS[t]
            }
            return indexes, uniques, defaults

        before = shape()
        command.upgrade(alembic_config, REVISION)
        eng.dispose()
        assert shape() == before
        if eng.dialect.name == "postgresql":
            # The default still yields the current instant on the new type.
            with eng.begin() as conn:
                conn.execute(
                    text(
                        "INSERT INTO requirement_traces (requirement_id, requirement, impacted_components, "
                        "acceptance_criteria, test_scenarios) VALUES ('REQ-TZ-D', 'd', '[]', '[]', '[]')"
                    )
                )
                stored, now = conn.execute(
                    text("SELECT created_at, now() FROM requirement_traces WHERE requirement_id = 'REQ-TZ-D'")
                ).one()
            assert stored == now
    finally:
        eng.dispose()
