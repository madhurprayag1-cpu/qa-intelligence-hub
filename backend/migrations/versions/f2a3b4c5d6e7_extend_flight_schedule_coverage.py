"""extend synthetic flight schedule coverage across a rolling five-year window

Revision ID: f2a3b4c5d6e7
Revises: e1f2a3b4c5d6
Create Date: 2026-10-08 00:00:00.000000

The window used to be computed from the day the migration ran, so the same
revision loaded different rows on different days. It is now anchored to the
fixed date ``SCHEDULE_ANCHOR`` (2026-12-14): a fresh database gets the same
rows on every day, and they are exactly the rows a run on 2026-12-14 loaded.
The window 2024-12-14 .. 2029-12-14 contains the fixed seed flights of
app/db/seed_flights.py (2026-10-15/16). Databases that already ran this
revision are not touched (Alembic never re-runs it).
"""

from datetime import date, datetime, timedelta
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

from app.db.seed import AIRLINES
from app.db.seed_airports import AIRPORTS
from app.db.seed_flights import generate_schedule_flights


revision: str = "f2a3b4c5d6e7"
down_revision: Union[str, Sequence[str], None] = "e1f2a3b4c5d6"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


# Fixed anchor of the schedule window. Frozen: changing it changes what a fresh
# database contains, which needs a new migration instead. f3b4c5d6e7f8 uses the
# same date for its boundary days.
SCHEDULE_ANCHOR = date(2026, 12, 14)


def _shift_years(value: date, years: int) -> date:
    try:
        return value.replace(year=value.year + years)
    except ValueError:
        # Handles Feb 29 when moving to a non-leap year (same rule as f3b4c5d6e7f8).
        return value.replace(year=value.year + years, day=28)


def _schedule_window(today: date) -> tuple[date, date]:
    """Two years back to three years ahead of ``today`` (upgrade passes SCHEDULE_ANCHOR).

    Identical to ``today.replace(year=...)`` on every day except 29 February,
    where replace() raised ValueError; that day now maps to 28 February.
    """
    return _shift_years(today, -2), _shift_years(today, 3)


def upgrade() -> None:
    bind = op.get_bind()
    metadata = sa.MetaData()
    flights = sa.Table("flights", metadata, autoload_with=bind)
    airlines = sa.Table("airlines", metadata, autoload_with=bind)
    airports = sa.Table("airports", metadata, autoload_with=bind)

    # Two years of historical and three years of future schedule data around
    # the fixed anchor date (not the day the migration runs).
    start_date, end_date = _schedule_window(SCHEDULE_ANCHOR)

    # CI applies Alembic before the normal seed runner, while production
    # databases may already contain these reference rows. Make the migration
    # self-contained and idempotent for the flight schedule data it introduces.
    seeded_at = datetime.utcnow()
    existing_airlines = {
        row.code
        for row in bind.execute(sa.select(airlines.c.code))
    }
    missing_airlines = [
        {**item, "created_at": seeded_at}
        for item in AIRLINES
        if item["code"] not in existing_airlines
    ]
    if missing_airlines:
        bind.execute(airlines.insert(), missing_airlines)

    existing_airports = {
        row.code
        for row in bind.execute(sa.select(airports.c.code))
    }
    missing_airports = [
        {**item, "created_at": seeded_at}
        for item in AIRPORTS
        if item["code"] not in existing_airports
    ]
    if missing_airports:
        bind.execute(airports.insert(), missing_airports)

    airline_ids = {
        row.code: row.id
        for row in bind.execute(sa.select(airlines.c.code, airlines.c.id))
    }
    airport_ids = {
        row.code: row.id
        for row in bind.execute(sa.select(airports.c.code, airports.c.id))
    }

    existing_keys = {
        (row.flight_number, row.departure_time)
        for row in bind.execute(
            sa.select(flights.c.flight_number, flights.c.departure_time)
        )
    }

    seeded_at = datetime.utcnow()
    rows = []
    for item in generate_schedule_flights(start_date, end_date):
        key = (item["flight_number"], item["departure"])
        if key in existing_keys:
            continue

        rows.append(
            {
                "flight_number": item["flight_number"],
                "airline_id": airline_ids[item["airline"]],
                "origin_id": airport_ids[item["origin"]],
                "destination_id": airport_ids[item["destination"]],
                "departure_time": item["departure"],
                "arrival_time": item["departure"] + timedelta(minutes=item["duration_minutes"]),
                "duration_minutes": item["duration_minutes"],
                "total_seats": item["total_seats"],
                "available_seats": item["available_seats"],
                "base_price": item["base_price"],
                "active": True,
                "created_at": seeded_at,
            }
        )

    # Chunk inserts so the migration remains safe for PostgreSQL parameter
    # limits while still loading tens of thousands of deterministic instances.
    for offset in range(0, len(rows), 1000):
        bind.execute(flights.insert(), rows[offset : offset + 1000])

    # Search is always constrained by route + calendar-day range. This
    # composite index keeps long-range date searches efficient.
    op.create_index(
        "ix_flights_route_departure",
        "flights",
        ["origin_id", "destination_id", "departure_time"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_flights_route_departure", table_name="flights")
    # Flight schedule rows are intentionally retained on downgrade to avoid
    # destructive deletion of data that may already be referenced by bookings.
