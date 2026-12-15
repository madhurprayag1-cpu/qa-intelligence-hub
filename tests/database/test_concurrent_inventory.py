"""Concurrent seat inventory and payment integrity on PostgreSQL.

Sync routes run in FastAPI's threadpool, so overlapping requests really
interleave. These tests fire simultaneous requests at the real app and
database and assert the invariants the row locks in bookings.py/payments.py
protect: no oversold seat, one payment per booking, seats restored once.
They need PostgreSQL row locking (SELECT ... FOR UPDATE), so they are skipped
on the hermetic SQLite fixtures and run in the CI backend job.
"""

import secrets
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.db.database import SessionLocal, engine
from app.main import app
from app.models.airline import Airline
from app.models.airport import Airport
from app.models.flight import Flight
from conftest import auth_headers

pytestmark = pytest.mark.skipif(
    engine.dialect.name != "postgresql",
    reason="needs PostgreSQL row locks (SELECT ... FOR UPDATE)",
)

WORKERS = 8


@pytest.fixture()
def last_seat_flight():
    """A throwaway flight with exactly one seat left, removed afterwards."""
    with SessionLocal() as db:
        airline = db.execute(select(Airline)).scalars().first()
        origin, destination = db.execute(select(Airport).limit(2)).scalars().all()
        now = datetime.utcnow() + timedelta(days=30)
        flight = Flight(
            flight_number="CC" + secrets.token_hex(2).upper(),
            airline_id=airline.id,
            origin_id=origin.id,
            destination_id=destination.id,
            departure_time=now,
            arrival_time=now + timedelta(hours=2),
            duration_minutes=120,
            total_seats=1,
            available_seats=1,
            base_price=100,
            active=True,
        )
        db.add(flight)
        db.commit()
        flight_id = flight.id
    yield flight_id
    with SessionLocal() as db:
        from app.models.booking import Booking
        from app.models.payment import Payment

        booking_ids = db.execute(select(Booking.id).where(Booking.flight_id == flight_id)).scalars().all()
        for payment in db.execute(select(Payment).where(Payment.booking_id.in_(booking_ids))).scalars():
            db.delete(payment)
        db.flush()  # payments before bookings: FK order
        for booking in db.execute(select(Booking).where(Booking.flight_id == flight_id)).scalars():
            db.delete(booking)
        db.flush()
        flight = db.get(Flight, flight_id)
        if flight:
            db.delete(flight)
        db.commit()


def _post_parallel(client, calls):
    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        return list(pool.map(lambda call: call(), calls))


def _book(client, flight_id):
    return client.post(
        "/bookings",
        headers=auth_headers(),
        json={
            "flight_id": flight_id,
            "passenger_name": "Concurrency QA",
            "passenger_email": "concurrency@synthetic.qahub.io",
            "seats": 1,
            "payment_method": "CREDIT_CARD",
        },
    )


def _available(flight_id):
    with SessionLocal() as db:
        return db.get(Flight, flight_id).available_seats


def test_concurrent_bookings_never_oversell_the_last_seat(last_seat_flight):
    client = TestClient(app)
    responses = _post_parallel(client, [lambda: _book(client, last_seat_flight)] * WORKERS)
    codes = sorted(r.status_code for r in responses)
    assert codes.count(201) == 1, codes
    assert codes.count(409) == WORKERS - 1, codes
    assert _available(last_seat_flight) == 0


def test_concurrent_payments_for_one_booking_create_exactly_one(last_seat_flight):
    client = TestClient(app)
    booking_id = _book(client, last_seat_flight).json()["id"]
    pay = lambda: client.post(  # noqa: E731
        "/payments",
        headers=auth_headers(),
        json={"booking_id": booking_id, "method": "CASH"},
    )
    responses = _post_parallel(client, [pay] * WORKERS)
    codes = sorted(r.status_code for r in responses)
    assert codes.count(201) == 1, codes
    assert codes.count(409) == WORKERS - 1, codes
    # The row lock in payments.py serialises the attempts, so the losers get the
    # router's 409, never the unique index's IntegrityError (a 500).
    conflicts = [r.json() for r in responses if r.status_code == 409]
    assert conflicts == [{"detail": "Payment already exists for this booking"}] * (WORKERS - 1)


def test_concurrent_cancellations_restore_seats_once(last_seat_flight):
    client = TestClient(app)
    booking_id = _book(client, last_seat_flight).json()["id"]
    assert _available(last_seat_flight) == 0
    cancel = lambda: client.post(f"/bookings/{booking_id}/cancel", headers=auth_headers())  # noqa: E731
    responses = _post_parallel(client, [cancel] * WORKERS)
    codes = sorted(r.status_code for r in responses)
    assert codes.count(200) == 1, codes
    assert codes.count(409) == WORKERS - 1, codes
    assert _available(last_seat_flight) == 1
