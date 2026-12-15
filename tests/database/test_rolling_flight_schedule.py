"""Searches for "tomorrow" keep finding flights after the frozen migration window.

Migrations f2a3b4c5d6e7/f3b4c5d6e7f8 load schedules for 2024-12-14 .. 2029-12-14
only. Before the rolling seed window, a run on or after 2029-12-14 found no
flights for tomorrow: neither the boot seed nor the hermetic test fixture
added any. These tests use dates past 2029-12-13.
"""

from datetime import date, datetime, timedelta

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker

from app.db.database import Base
from app.db.seed import seed_airlines
from app.db.seed_airports import seed_airports
from app.db.seed_flights import (
    ROLLING_SCHEDULE_DAYS,
    SCHEDULE_ORIGIN,
    SCHEDULE_TEMPLATES,
    generate_schedule_flights,
    rolling_schedule_window,
    seed_flights,
)
from app.models.flight import Flight
from tests.conftest import hermetic_fixture_dates

LATE_DAYS = [date(2029, 12, 14), date(2030, 1, 10), date(2031, 2, 28), date(2032, 2, 29)]


@pytest.fixture()
def session_factory(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'rolling.db'}")
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    seed_airlines(factory)
    seed_airports(factory)
    yield factory
    engine.dispose()


def _flights_on(factory, day: date) -> list[Flight]:
    start = datetime(day.year, day.month, day.day)
    with factory() as db:
        return list(
            db.scalars(
                select(Flight).where(Flight.departure_time >= start, Flight.departure_time < start + timedelta(days=1))
            )
        )


@pytest.mark.parametrize("today", LATE_DAYS)
def test_hermetic_fixture_seeds_tomorrow_after_migration_window(today):
    assert today + timedelta(days=1) in hermetic_fixture_dates(today)


@pytest.mark.parametrize("today", LATE_DAYS)
def test_rolling_window_starts_tomorrow(today):
    assert rolling_schedule_window(today) == (today + timedelta(days=1), today + timedelta(days=ROLLING_SCHEDULE_DAYS))


def test_seed_after_migration_window_schedules_tomorrow(session_factory):
    today = date(2030, 1, 10)
    seed_flights(session_factory, today=today)

    tomorrow = _flights_on(session_factory, today + timedelta(days=1))
    assert len(tomorrow) == len(SCHEDULE_TEMPLATES)
    assert sum(1 for f in tomorrow if f.flight_number in {"A3101", "A3103"}) == 2
    assert _flights_on(session_factory, today + timedelta(days=ROLLING_SCHEDULE_DAYS))
    assert not _flights_on(session_factory, today)
    assert not _flights_on(session_factory, today + timedelta(days=ROLLING_SCHEDULE_DAYS + 1))


def test_rolling_rows_match_the_migration_rows_for_the_same_day(session_factory):
    """A rolling row has the seats and price the migration loads for that day."""
    today = date(2027, 3, 1)
    seed_flights(session_factory, today=today)

    day = today + timedelta(days=1)
    migration_rows = {
        r["flight_number"]: r
        for r in generate_schedule_flights(SCHEDULE_ORIGIN, day)
        if r["departure"].date() == day
    }
    for flight in _flights_on(session_factory, day):
        expected = migration_rows[flight.flight_number]
        assert (flight.available_seats, flight.base_price) == (expected["available_seats"], expected["base_price"])


def test_rolling_seed_is_insert_only(session_factory):
    today = date(2030, 1, 10)
    seed_flights(session_factory, today=today)
    with session_factory() as db:
        count = db.scalar(select(func.count()).select_from(Flight))
        flight = _flights_on(session_factory, today + timedelta(days=1))[0]
        live = db.get(Flight, flight.id)
        live.available_seats = 3
        live.active = False
        db.commit()
        flight_id = live.id

    seed_flights(session_factory, today=today)
    seed_flights(session_factory, today=today + timedelta(days=1))

    with session_factory() as db:
        assert db.scalar(select(func.count()).select_from(Flight)) == count + len(SCHEDULE_TEMPLATES)
        live = db.get(Flight, flight_id)
        assert (live.available_seats, live.active) == (3, False)
