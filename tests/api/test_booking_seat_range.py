"""POST /bookings and cancel never write a seat count outside 0..total_seats.

The flights CHECK ck_flights_available_seats_within_capacity (migration
a9b0c1d2e3f4) refuses such a write, so the OVERBOOKING_RACE simulation must
show its defect in the response only, and a cancel must not restore seats
past the flight's capacity.
"""

from contextlib import contextmanager

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.models.flight import Flight
from tests.conftest import authenticated

OVERBOOK = {"X-Simulate-Defect": "OVERBOOKING_RACE"}


def _payload(flight: Flight, seats: int = 2) -> dict:
    return {
        "flight_id": flight.id,
        "passenger_name": "Seat Range Tester",
        "passenger_email": "seat-range@qahub.io",
        "seats": seats,
    }


@contextmanager
def _flight_with_seats(db: Session, seats: int):
    """An active flight set to ``seats`` available (or its capacity for -1), restored afterwards."""
    flight = (
        db.query(Flight)
        .filter(Flight.active.is_(True), Flight.total_seats >= 10)
        .order_by(Flight.id.desc())
        .first()
    )
    assert flight is not None
    original = flight.available_seats
    flight.available_seats = flight.total_seats if seats == -1 else seats
    db.commit()
    try:
        yield flight
    finally:
        db.rollback()
        db.refresh(flight)
        flight.available_seats = original
        db.commit()


def test_overbooking_simulation_is_accepted_but_stores_zero_not_a_negative_count(client: TestClient, db_session: Session):
    with _flight_with_seats(db_session, 1) as flight:
        with authenticated(client):
            res = client.post("/bookings", json=_payload(flight, 3), headers=OVERBOOK)
        assert res.status_code == 201, res.text
        assert res.json()["seats"] == 3 and res.json()["status"] == "CONFIRMED"
        db_session.refresh(flight)
        assert flight.available_seats == 0


def test_overbooking_simulation_with_enough_seats_books_normally(client: TestClient, db_session: Session):
    with _flight_with_seats(db_session, 5) as flight:
        with authenticated(client):
            normal = client.post("/bookings", json=_payload(flight, 2))
            simulated = client.post("/bookings", json=_payload(flight, 2), headers=OVERBOOK)
        assert normal.status_code == simulated.status_code == 201
        assert set(simulated.json()) == set(normal.json())  # response shape unchanged
        db_session.refresh(flight)
        assert flight.available_seats == 1


def test_cancel_never_restores_seats_past_capacity(client: TestClient, db_session: Session):
    """A booking accepted by the simulation took fewer seats than it holds."""
    with _flight_with_seats(db_session, 0) as flight:
        with authenticated(client):
            booking = client.post("/bookings", json=_payload(flight, 2), headers=OVERBOOK)
        assert booking.status_code == 201, booking.text

        # Meanwhile every other seat on the flight was freed.
        db_session.refresh(flight)
        flight.available_seats = flight.total_seats
        db_session.commit()

        with authenticated(client):
            cancel = client.post(f"/bookings/{booking.json()['id']}/cancel")
        assert cancel.status_code == 200, cancel.text
        assert cancel.json()["seats_released"] == 2  # response unchanged
        db_session.refresh(flight)
        assert flight.available_seats == flight.total_seats


def test_cancel_restores_seats_normally_below_capacity(client: TestClient, db_session: Session):
    with _flight_with_seats(db_session, 6) as flight:
        with authenticated(client):
            booking = client.post("/bookings", json=_payload(flight, 2))
            assert booking.status_code == 201
            cancel = client.post(f"/bookings/{booking.json()['id']}/cancel")
        assert cancel.status_code == 200
        db_session.refresh(flight)
        assert flight.available_seats == 6
