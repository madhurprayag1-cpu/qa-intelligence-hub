"""Migrations f2a3b4c5d6e7 and f3b4c5d6e7f8 load the same schedule on every day.

They used to build their flight window from ``date.today()``, so a fresh
database got different rows depending on the day it was migrated. Both now use
the fixed SCHEDULE_ANCHOR (2026-12-14): window 2024-12-14 .. 2029-12-14, which
holds the fixed seed flights of app/db/seed_flights.py.
"""

import ast
import importlib.util
import uuid
from datetime import date
from pathlib import Path

import pytest
from sqlalchemy import func, select

from app.db.seed_flights import FLIGHTS
from app.models.flight import Flight
from tests.conftest import SCHEDULE_ANCHOR

VERSIONS = Path(__file__).resolve().parents[2] / "backend" / "migrations" / "versions"
SCHEDULE = "f2a3b4c5d6e7_extend_flight_schedule_coverage.py"
BOUNDARY = "f3b4c5d6e7f8_repair_calendar_year_boundaries.py"
WINDOW = (date(2024, 12, 14), date(2029, 12, 14))


def _load(filename: str):
    spec = importlib.util.spec_from_file_location(f"_mig_{uuid.uuid4().hex}", VERSIONS / filename)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("filename", [SCHEDULE, BOUNDARY])
def test_migration_code_never_reads_the_current_date(filename):
    tree = ast.parse((VERSIONS / filename).read_text())
    calls = {
        node.func.attr for node in ast.walk(tree) if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
    }
    assert "today" not in calls
    assert "now" not in calls


def test_both_migrations_and_the_test_fixture_share_one_anchor():
    assert _load(SCHEDULE).SCHEDULE_ANCHOR == _load(BOUNDARY).SCHEDULE_ANCHOR == SCHEDULE_ANCHOR == date(2026, 12, 14)


def test_window_and_boundary_days_are_fixed():
    schedule, boundary = _load(SCHEDULE), _load(BOUNDARY)
    assert schedule._schedule_window(schedule.SCHEDULE_ANCHOR) == WINDOW
    assert (
        boundary._shift_years(boundary.SCHEDULE_ANCHOR, -2),
        boundary._shift_years(boundary.SCHEDULE_ANCHOR, 3),
    ) == WINDOW


def test_window_holds_every_fixed_seed_flight():
    start, end = WINDOW
    assert all(start <= item["departure"].date() <= end for item in FLIGHTS)


def test_loaded_schedule_spans_the_fixed_window(db_rollback_session):
    """PostgreSQL: the migrated test database; offline: the SQLite fixture built the same way.

    A3103 exists only in the generated schedule (not in the fixed seed list).
    """
    first, last = db_rollback_session.execute(
        select(func.min(Flight.departure_time), func.max(Flight.departure_time)).where(Flight.flight_number == "A3103")
    ).one()
    assert (first.date(), last.date()) == WINDOW
