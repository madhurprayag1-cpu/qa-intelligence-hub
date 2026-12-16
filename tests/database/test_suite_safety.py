"""Test-suite safety guards (roadmap P2-14).

* Year shifts relative to today must not crash on 29 February (next: 2028).
* The suite refuses a non-local DATABASE_URL unless explicitly allowed.
* REQUIRE_POSTGRES=1 turns a skipped (PostgreSQL-only) test into a failure.
* db_rollback_session leaves nothing behind.

The guard tests start a separate pytest process (a few seconds each) because
the guard runs while the test conftest is imported.
"""

import importlib.util
import os
import subprocess
import sys
import textwrap
import uuid
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import select

from app.models.airline import Airline
from app.db.database import engine as _app_engine
from conftest import _offline_engine, rollback_session, schedule_fixture_dates
from tests.helpers.dates import shift_years
from tests.helpers.db_safety import (
    ALLOW_NON_LOCAL_ENV,
    REQUIRE_POSTGRES_ENV,
    is_local_database_url,
    non_local_database_error,
    require_postgres_error,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
MIGRATIONS = REPO_ROOT / "backend" / "migrations" / "versions"
LEAP_DAY = date(2028, 2, 29)


# --- year shift -------------------------------------------------------------


def test_plain_replace_fails_on_leap_day():
    """The bug: the old conftest and migration code raised on 29 February."""
    with pytest.raises(ValueError):
        LEAP_DAY.replace(year=LEAP_DAY.year - 2)


@pytest.mark.parametrize(
    ("value", "years", "expected"),
    [
        (LEAP_DAY, -2, date(2026, 2, 28)),
        (LEAP_DAY, 3, date(2031, 2, 28)),
        (LEAP_DAY, 4, date(2032, 2, 29)),
        (date(2026, 12, 14), -2, date(2024, 12, 14)),
        (date(2027, 2, 28), 1, date(2028, 2, 28)),
        (datetime(2028, 2, 29, 13, 45), 1, datetime(2029, 2, 28, 13, 45)),
    ],
)
def test_shift_years(value, years, expected):
    assert shift_years(value, years) == expected


def test_shift_years_matches_replace_on_every_other_day():
    day = date(2027, 1, 1)
    while day < date(2029, 1, 1):
        if (day.month, day.day) != (2, 29):
            for years in (-2, 3):
                assert shift_years(day, years) == day.replace(year=day.year + years)
        day += timedelta(days=1)


def test_conftest_fixture_dates_survive_leap_day():
    assert schedule_fixture_dates(LEAP_DAY) == [
        date(2026, 2, 28),
        LEAP_DAY - timedelta(days=365),
        LEAP_DAY + timedelta(days=1),
        LEAP_DAY + timedelta(days=365),
        LEAP_DAY + timedelta(days=730),
        date(2031, 2, 28),
    ]


def _load_migration(filename: str):
    spec = importlib.util.spec_from_file_location(f"_mig_{uuid.uuid4().hex}", MIGRATIONS / filename)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_schedule_migration_window_is_unchanged_except_on_leap_day():
    window = _load_migration("f2a3b4c5d6e7_extend_flight_schedule_coverage.py")._schedule_window
    boundary = _load_migration("f3b4c5d6e7f8_repair_calendar_year_boundaries.py")._shift_years

    assert window(LEAP_DAY) == (date(2026, 2, 28), date(2031, 2, 28))
    # The follow-up boundary migration seeds the same two edge days.
    assert window(LEAP_DAY) == (boundary(LEAP_DAY, -2), boundary(LEAP_DAY, 3))

    day = date(2027, 1, 1)
    while day < date(2029, 1, 1):
        if (day.month, day.day) != (2, 29):
            assert window(day) == (day.replace(year=day.year - 2), day.replace(year=day.year + 3))
        day += timedelta(days=1)


# --- non-local database guard -------------------------------------------------


@pytest.mark.parametrize(
    "url",
    [
        "sqlite:///:memory:",
        "sqlite:///./qa_intelligence.db",
        "postgresql+psycopg://qa@localhost:5499/qa",
        "postgresql+psycopg://qa:secret@127.0.0.1:5432/qa",
        "postgresql+psycopg://qa@[::1]:5432/qa",
        "postgresql+psycopg://qa@/qa?host=/var/run/postgresql",
    ],
)
def test_local_database_urls_are_allowed(url):
    assert is_local_database_url(url, {})
    assert non_local_database_error({"DATABASE_URL": url}, url) is None


@pytest.mark.parametrize(
    "url",
    [
        "postgresql+psycopg://u:p@ep-cool-name-123456-pooler.eu-central-1.aws.neon.tech/db",
        "postgresql://u:p@db.example.com:5432/prod",
        "postgres://u:p@postgres:5432/qa_intelligence",
        "not a url",
    ],
)
def test_non_local_database_urls_are_refused(url):
    error = non_local_database_error({"DATABASE_URL": url}, url)
    assert error and ALLOW_NON_LOCAL_ENV in error
    assert "p@" not in error and ":p" not in error, "the message must never echo credentials"
    assert non_local_database_error({"DATABASE_URL": url, ALLOW_NON_LOCAL_ENV: "1"}, url) is None


def test_remote_url_from_settings_file_is_refused_even_without_env_var():
    """settings can load DATABASE_URL from a .env file that os.environ does not show."""
    assert non_local_database_error({}, "postgresql+psycopg://u:p@db.example.com/prod")


def test_pghost_pointing_elsewhere_counts_as_non_local():
    url = "postgresql+psycopg://qa@/qa"
    assert non_local_database_error({"DATABASE_URL": url, "PGHOST": "db.example.com"}, url)


def test_require_postgres_needs_a_postgres_database_url():
    pg = "postgresql+psycopg://qa@localhost:5499/qa"
    assert require_postgres_error({}, "sqlite:///:memory:") is None
    assert require_postgres_error({REQUIRE_POSTGRES_ENV: "1"}, "sqlite:///./qa.db")
    # settings may hold a Postgres URL from .env while the suite runs offline.
    assert require_postgres_error({REQUIRE_POSTGRES_ENV: "1"}, pg)
    assert require_postgres_error({REQUIRE_POSTGRES_ENV: "1", "DATABASE_URL": pg}, pg) is None


def _run_pytest(tmp_path: Path, test_body: str, **env_overrides: str) -> subprocess.CompletedProcess:
    """Run one throwaway test file with the real test conftest loaded as a plugin."""
    test_file = tmp_path / "test_probe.py"
    test_file.write_text(textwrap.dedent(test_body))
    env = {
        k: v
        for k, v in os.environ.items()
        if k not in {"DATABASE_URL", "PGHOST", ALLOW_NON_LOCAL_ENV, REQUIRE_POSTGRES_ENV, "PYTEST_ADDOPTS"}
    }
    env["PYTHONPATH"] = os.pathsep.join(str(REPO_ROOT / p) for p in (".", "backend", "qa-engine", "ai-engine"))
    env.update(env_overrides)
    return subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "-q",
            "-p",
            "no:cacheprovider",
            "-c",
            os.devnull,
            "--rootdir",
            str(tmp_path),
            "-p",
            "tests.conftest",
            str(test_file),
        ],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=180,
    )


PASSING_PROBE = "def test_ok():\n    assert True\n"
SKIPPING_PROBE = """
import pytest

@pytest.mark.skipif(True, reason="needs PostgreSQL")
def test_postgres_only():
    pass
"""
LOCAL_PG = "postgresql+psycopg://qa@localhost:1/never_connected"
REMOTE_PG = "postgresql+psycopg://qa:topsecret@db.example.com:5432/prod"


def test_suite_refuses_a_remote_database_url(tmp_path):
    result = _run_pytest(tmp_path, PASSING_PROBE, DATABASE_URL=REMOTE_PG)
    output = result.stdout + result.stderr
    assert result.returncode != 0, output
    assert "Refusing to run the test suite against host 'db.example.com'" in output
    assert "topsecret" not in output
    assert "1 passed" not in output


def test_suite_runs_against_a_remote_url_only_with_explicit_opt_in(tmp_path):
    result = _run_pytest(tmp_path, PASSING_PROBE, DATABASE_URL=REMOTE_PG, **{ALLOW_NON_LOCAL_ENV: "1"})
    assert result.returncode == 0, result.stdout + result.stderr
    assert "1 passed" in result.stdout


def test_require_postgres_refuses_to_run_offline(tmp_path):
    result = _run_pytest(tmp_path, PASSING_PROBE, **{REQUIRE_POSTGRES_ENV: "1"})
    output = result.stdout + result.stderr
    assert result.returncode != 0, output
    assert f"{REQUIRE_POSTGRES_ENV}=1" in output


def test_skips_stay_skips_without_require_postgres(tmp_path):
    result = _run_pytest(tmp_path, SKIPPING_PROBE, DATABASE_URL=LOCAL_PG)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "1 skipped" in result.stdout


def test_require_postgres_turns_a_skip_into_a_failure(tmp_path):
    result = _run_pytest(tmp_path, SKIPPING_PROBE, DATABASE_URL=LOCAL_PG, **{REQUIRE_POSTGRES_ENV: "1"})
    output = result.stdout + result.stderr
    assert result.returncode != 0, output
    assert "skipped" not in result.stdout.splitlines()[-1]
    assert "needs PostgreSQL" in output and "must run, not skip" in output


# --- per-test rollback --------------------------------------------------------


def test_rollback_session_discards_committed_rows():
    bind_engine = _app_engine if "DATABASE_URL" in os.environ else _offline_engine
    with rollback_session(bind_engine) as session:
        taken = set(session.execute(select(Airline.code)).scalars())
        code = next(c for c in (f"Z{n:02d}" for n in range(100)) if c not in taken)  # airlines.code is 3 chars
        session.add(Airline(code=code, name="Rollback Probe Air", country="Nowhere", active=True))
        session.commit()  # only releases a SAVEPOINT
        assert session.execute(select(Airline.id).where(Airline.code == code)).first() is not None
    with bind_engine.connect() as conn:
        assert conn.execute(select(Airline.id).where(Airline.code == code)).first() is None


def test_rollback_session_survives_an_integrity_error(db_rollback_session):
    from sqlalchemy.exc import IntegrityError

    existing = db_rollback_session.execute(select(Airline)).scalars().first()
    assert existing is not None
    db_rollback_session.add(Airline(code=existing.code, name="Duplicate", country="Nowhere", active=True))
    with pytest.raises(IntegrityError):
        db_rollback_session.commit()
    db_rollback_session.rollback()
    assert db_rollback_session.execute(select(Airline)).scalars().first() is not None
