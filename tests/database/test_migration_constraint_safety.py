"""Migration c8d9e0f1a2b3 must not fail a deploy because of rows already in the database.

Production already holds data. On PostgreSQL the new CHECKs are NOT VALID, so
old rows that break a rule stay and the upgrade succeeds; and the unique
(flight_number, departure_time) key is skipped, not forced, when duplicates
exist. Both are tested on a scratch database: a new PostgreSQL database next
to the test database (CI), or a temporary SQLite file offline. SQLite rebuilds
the table to add a CHECK, so there only the duplicate-flight path is checked.
"""

import pytest
from alembic import command
from sqlalchemy import create_engine, inspect, text

from tests.helpers.migrations import scratch_url_for

BEFORE = "a7c8d9e0f1b2"
REVISION = "c8d9e0f1a2b3"
FLIGHT_UNIQUE = "uq_flights_flight_number_departure_time"


@pytest.fixture()
def scratch_url(monkeypatch, tmp_path):
    """Empty database for one test; Alembic's env.py reads settings.database_url."""
    yield from scratch_url_for(monkeypatch, tmp_path, "ckmig", "scratch.db")


def _duplicate_one_flight(conn) -> int:
    """Copies an existing flight with the same number and departure; returns the copy's id."""
    columns = (
        "flight_number, airline_id, origin_id, destination_id, departure_time, arrival_time, "
        "duration_minutes, total_seats, available_seats, base_price, active, created_at"
    )
    source = conn.execute(text("SELECT min(id) FROM flights")).scalar_one()
    conn.execute(text(f"INSERT INTO flights ({columns}) SELECT {columns} FROM flights WHERE id = :id"), {"id": source})
    return conn.execute(text("SELECT max(id) FROM flights")).scalar_one()


def _insert_old_bad_rows(conn) -> None:
    """Rows written before the CHECKs existed, each breaking one new rule."""
    flight_id = conn.execute(text("SELECT min(id) FROM flights")).scalar_one()
    conn.execute(
        text(
            "INSERT INTO bookings (reference, flight_id, passenger_name, passenger_email, seats, base_fare, "
            "ancillary_amount, total_amount, status, created_at) VALUES ('OLDBAD01', :flight, 'Old', "
            "'old@example.com', 0, -1, 0, -1, 'PENDING', now())"
        ),
        {"flight": flight_id},
    )
    booking_id = conn.execute(text("SELECT id FROM bookings WHERE reference = 'OLDBAD01'")).scalar_one()
    conn.execute(
        text(
            "INSERT INTO payments (booking_id, amount, currency, method, status, three_ds_required, "
            "three_ds_status, authorization_status, retry_count, created_at, updated_at) VALUES "
            "(:booking, 0, 'EUR', 'CARD', 'REFUNDED_TWICE', false, 'NOT_REQUIRED', 'PENDING', 0, now(), now())"
        ),
        {"booking": booking_id},
    )


def test_upgrade_keeps_old_rows_and_skips_unique_when_duplicates_exist(scratch_url, alembic_config):
    command.upgrade(alembic_config, BEFORE)
    scratch = create_engine(scratch_url)
    postgres = scratch.dialect.name == "postgresql"
    try:
        with scratch.begin() as conn:
            duplicate_id = _duplicate_one_flight(conn)
            if postgres:
                _insert_old_bad_rows(conn)

        command.upgrade(alembic_config, REVISION)  # must not raise

        uniques = {u["name"] for u in inspect(scratch).get_unique_constraints("flights")}
        assert FLIGHT_UNIQUE not in uniques
        if postgres:
            with scratch.connect() as conn:
                assert conn.execute(text("SELECT status FROM bookings WHERE reference = 'OLDBAD01'")).scalar_one() == (
                    "PENDING"
                )
                assert conn.execute(text("SELECT count(*) FROM payments WHERE status = 'REFUNDED_TWICE'")).scalar_one()
                assert not conn.execute(
                    text("SELECT convalidated FROM pg_constraint WHERE conname = 'ck_bookings_status'")
                ).scalar_one()

        # Downgrade works without the unique key, and once the duplicate is
        # gone the next upgrade adds it.
        command.downgrade(alembic_config, BEFORE)
        with scratch.begin() as conn:
            conn.execute(text("DELETE FROM flights WHERE id = :id"), {"id": duplicate_id})
            if postgres:
                conn.execute(text("DELETE FROM payments WHERE status = 'REFUNDED_TWICE'"))
                conn.execute(text("DELETE FROM bookings WHERE reference = 'OLDBAD01'"))
        command.upgrade(alembic_config, REVISION)
        uniques = {u["name"] for u in inspect(scratch).get_unique_constraints("flights")}
        assert FLIGHT_UNIQUE in uniques
    finally:
        scratch.dispose()
