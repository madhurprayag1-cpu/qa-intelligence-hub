"""Roadmap P2-17: boot-time seeding must never overwrite or duplicate live data.

render_start.sh runs ``python -m app.db.init_db`` on every boot. These tests run
the seed twice against a SQLite database and prove the second run inserts
nothing, changes no existing row, and that SEED_ON_START=false skips seeding.
"""

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker

from app.db import init_db
from app.db.database import Base
from app.db.seed import AIRLINES
from app.db.seed_airports import AIRPORTS
from app.db.seed_flights import FLIGHTS, ROLLING_SCHEDULE_DAYS, SCHEDULE_TEMPLATES
from app.models.airline import Airline
from app.models.airport import Airport
from app.models.flight import Flight

SEEDED_MODELS = (Airline, Airport, Flight)
# FLIGHTS (October 2026) never overlap the rolling window, which starts tomorrow.
SEEDED_FLIGHTS = len(FLIGHTS) + ROLLING_SCHEDULE_DAYS * len(SCHEDULE_TEMPLATES)


@pytest.fixture()
def session_factory(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'seed.db'}")
    Base.metadata.create_all(engine)
    yield sessionmaker(bind=engine, autoflush=False, autocommit=False)
    engine.dispose()


def _counts(session_factory):
    with session_factory() as db:
        return {m.__name__: db.scalar(select(func.count()).select_from(m)) for m in SEEDED_MODELS}


def _first_seed_flight(db):
    return db.execute(
        select(Flight).where(
            Flight.flight_number == FLIGHTS[0]["flight_number"],
            Flight.departure_time == FLIGHTS[0]["departure"],
        )
    ).scalar_one()


def test_second_seed_run_inserts_nothing_and_keeps_modified_rows(session_factory):
    init_db.seed_all(session_factory)
    first = _counts(session_factory)
    assert first == {"Airline": len(AIRLINES), "Airport": len(AIRPORTS), "Flight": SEEDED_FLIGHTS}

    # Simulate live data: a booking sold seats, an admin deactivated the flight
    # and renamed an airline. None of this may be reset by the next boot.
    with session_factory() as db:
        flight = _first_seed_flight(db)
        flight.available_seats = 7
        flight.total_seats = 999
        flight.active = False
        airline = db.execute(select(Airline).where(Airline.code == AIRLINES[0]["code"])).scalar_one()
        airline.name = "Renamed by operator"
        db.commit()

    init_db.seed_all(session_factory)

    assert _counts(session_factory) == first
    with session_factory() as db:
        flight = _first_seed_flight(db)
        assert (flight.available_seats, flight.total_seats, flight.active) == (7, 999, False)
        airline = db.execute(select(Airline).where(Airline.code == AIRLINES[0]["code"])).scalar_one()
        assert airline.name == "Renamed by operator"


def test_seed_only_fills_in_missing_rows(session_factory):
    init_db.seed_all(session_factory)
    with session_factory() as db:
        db.delete(_first_seed_flight(db))
        db.commit()

    init_db.seed_all(session_factory)

    assert _counts(session_factory)["Flight"] == SEEDED_FLIGHTS


@pytest.mark.parametrize("value", ["false", "FALSE", "0", "no", "off", " False "])
def test_seed_on_start_false_skips_seeding(session_factory, value):
    assert init_db.main({"SEED_ON_START": value}, session_factory) is False
    assert _counts(session_factory) == {"Airline": 0, "Airport": 0, "Flight": 0}


@pytest.mark.parametrize("environ", [{}, {"SEED_ON_START": "true"}, {"SEED_ON_START": "1"}])
def test_seed_on_start_defaults_to_enabled(session_factory, environ):
    assert init_db.main(environ, session_factory) is True
    assert _counts(session_factory)["Flight"] == SEEDED_FLIGHTS
