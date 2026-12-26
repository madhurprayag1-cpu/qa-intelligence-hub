"""Flights a test can still book.

The seeded schedule starts in December 2024, so "the first flight" has already
left, and a departed flight can be neither booked, paid nor cancelled. Tests
that need any bookable flight take one from here. ``GET /flights`` cannot
supply it: it lists the 100 earliest departures.
"""

from contextlib import contextmanager
from datetime import timedelta

from app.core.timeutil import utc_now
from app.db.database import get_db
from app.main import app
from app.models.flight import Flight

# Far enough ahead that no flight departs while the suite runs.
MARGIN = timedelta(days=1)


def not_departed():
    """Query filter: the flight leaves more than ``MARGIN`` from now."""
    return Flight.departure_time > utc_now() + MARGIN


def future_flights() -> list[dict]:
    """The next 100 active flights that leave more than ``MARGIN`` from now, earliest first."""
    # The app's own session, so the SQLite fallback of tests/conftest.py is used too.
    with contextmanager(app.dependency_overrides.get(get_db, get_db))() as db:
        flights = (
            db.query(Flight)
            .filter(Flight.active.is_(True), not_departed())
            .order_by(Flight.departure_time, Flight.id)
            .limit(100)
            .all()
        )
        rows = [{"id": f.id, "available_seats": f.available_seats, "base_price": float(f.base_price)} for f in flights]
    assert rows, "the seeded schedule has no future flight"
    return rows
