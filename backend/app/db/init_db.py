"""Database initialization and seeding runner.

Seeding is insert-only: each seeder adds missing reference rows and never
updates or deletes rows that already exist, so it is safe on every boot.
Set SEED_ON_START=false to skip seeding entirely (e.g. on a live database).
"""

import logging
import os
from app.db.seed import seed_airlines
from app.db.seed_airports import seed_airports
from app.db.seed_flights import seed_flights

logger = logging.getLogger("app.db.init_db")

_FALSE_VALUES = {"0", "false", "no", "off"}


def seeding_enabled(environ=None) -> bool:
    """SEED_ON_START defaults to on; 0/false/no/off (any case) turns it off."""
    value = (environ if environ is not None else os.environ).get("SEED_ON_START", "true")
    return value.strip().lower() not in _FALSE_VALUES


def seed_all(session_factory=None) -> None:
    """Seeds airlines, airports, and flights in sequential dependency order."""
    print("--> Seeding airlines...")
    seed_airlines(session_factory)
    print("--> Seeding airports...")
    seed_airports(session_factory)
    print("--> Seeding flights...")
    seed_flights(session_factory)
    print("--> All database seed data initialized successfully.")


def main(environ=None, session_factory=None) -> bool:
    """Run the seed unless SEED_ON_START disables it. Returns True if it ran."""
    if not seeding_enabled(environ):
        print("--> SEED_ON_START is disabled; skipping seed data.")
        return False
    seed_all(session_factory)
    return True


if __name__ == "__main__":
    main()
