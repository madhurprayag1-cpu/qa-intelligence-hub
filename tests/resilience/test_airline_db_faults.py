"""Airline business endpoints under a failing or slow database (gap review S11).

Faults are injected at the DBAPI cursor (see ``fault_injection.py``), so the
real routes, session, transaction and pool handle them. The suite checks:

- an outage answers the standard JSON error shape and leaks nothing;
- the API recovers as soon as the database does (no poisoned pool);
- a booking that fails mid-write leaves no partial write (seats, rows);
- a client retry with the same Idempotency-Key books exactly once;
- a slow database slows the answer but never corrupts it.

Gaps this suite recorded, both fixed:

- KG-RES-01 is fixed: a database outage answers 503 DATABASE_UNAVAILABLE with
  Retry-After, so clients can tell it from a bug (500); see
  ``test_database_outage_is_a_retryable_503``.
- KG-RES-02 is fixed (roadmap P2-8): on PostgreSQL every app transaction now
  starts with ``statement_timeout`` and ``idle_in_transaction_session_timeout``
  (app.db.database.install_transaction_timeouts); see
  ``test_business_requests_set_a_statement_timeout``.
"""

from __future__ import annotations

import socket
import time
import uuid

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.db.database import get_db
from app.main import app
from app.models.booking import Booking
from app.models.flight import Flight
from tests.conftest import auth_headers
from tests.helpers.flights import future_flights

from resilience.fault_injection import (
    OUTAGE_MESSAGE,
    app_session,
    database_fault,
    statement_contains,
    statement_starts_with,
)

SEARCH_URL = "/search/flights?origin=ATH&destination=SKG"
SEARCH_STATEMENT = statement_contains("FROM flights JOIN airlines")
SLOW_QUERY_SECONDS = 0.4


def _seats(flight_id: int) -> int:
    with app_session() as db:
        return db.execute(select(Flight.available_seats).where(Flight.id == flight_id)).scalar_one()


def _bookings_for(email: str) -> int:
    with app_session() as db:
        return len(db.execute(select(Booking.id).where(Booking.passenger_email == email)).all())


@pytest.fixture()
def bookable_flight_id(api) -> int:
    roomy = [f for f in future_flights() if f["available_seats"] >= 5]
    assert roomy, "seed data has no future flight with 5 free seats"
    return roomy[-1]["id"]


def _booking_payload(flight_id: int, email: str) -> dict:
    return {
        "flight_id": flight_id,
        "passenger_name": "Resilience Passenger",
        "passenger_email": email,
        "seats": 2,
        "payment_method": "CARD",
    }


def _unique_email() -> str:
    return f"resilience-{uuid.uuid4().hex[:12]}@synthetic.qahub.io"


def test_flight_search_outage_returns_json_error_without_leaking_internals(api):
    with database_fault(fail=True, when=SEARCH_STATEMENT) as fault:
        response = api.get(SEARCH_URL, headers={"X-Request-ID": "req-res-search-outage"})

    assert fault.faulted == 1
    assert response.headers["content-type"].startswith("application/json")
    body = response.json()
    assert response.status_code == 503
    assert body["error_code"] == "DATABASE_UNAVAILABLE"
    assert body["request_id"] == "req-res-search-outage"
    assert response.headers["x-request-id"] == "req-res-search-outage"
    # Never an empty result list that a client would render as "no flights".
    assert not isinstance(body, list)
    for internal in (OUTAGE_MESSAGE, "OperationalError", "Traceback", "SELECT"):
        assert internal not in response.text


def test_flight_search_recovers_after_database_outage(api):
    with database_fault(fail=True, when=SEARCH_STATEMENT):
        failures = [api.get(SEARCH_URL).status_code for _ in range(3)]
    assert failures == [503, 503, 503]

    # More requests than the PostgreSQL pool holds (5 + 5 overflow): every
    # pooled connection must be usable again once the database is back.
    recovered = [api.get(SEARCH_URL) for _ in range(12)]
    assert {r.status_code for r in recovered} == {200}
    assert all(len(r.json()) > 0 for r in recovered)


def test_booking_insert_failure_leaves_no_partial_write(api, bookable_flight_id):
    email = _unique_email()
    seats_before = _seats(bookable_flight_id)

    with database_fault(fail=True, when=statement_starts_with("INSERT INTO bookings")) as fault:
        response = api.post("/bookings", json=_booking_payload(bookable_flight_id, email), headers=auth_headers())

    assert fault.faulted >= 1
    assert response.status_code == 503
    assert response.json()["error_code"] == "DATABASE_UNAVAILABLE"
    # The seat decrement ran in the same transaction and must be rolled back.
    assert _seats(bookable_flight_id) == seats_before
    assert _bookings_for(email) == 0


def test_booking_retry_with_same_idempotency_key_books_exactly_once(api, bookable_flight_id):
    email = _unique_email()
    headers = {**auth_headers(), "Idempotency-Key": f"res-{uuid.uuid4().hex}"}
    payload = _booking_payload(bookable_flight_id, email)
    seats_before = _seats(bookable_flight_id)

    with database_fault(fail=True, when=statement_starts_with("INSERT INTO bookings")):
        failed = api.post("/bookings", json=payload, headers=headers)
    assert failed.status_code == 503

    # The failed attempt must not hold the key: the client's retry books.
    retried = api.post("/bookings", json=payload, headers=headers)
    assert retried.status_code == 201, retried.text
    assert "Idempotent-Replayed" not in retried.headers

    # A duplicate retry is replayed, not booked again.
    replayed = api.post("/bookings", json=payload, headers=headers)
    assert replayed.status_code == 201
    assert replayed.headers.get("Idempotent-Replayed") == "true"
    assert replayed.json()["reference"] == retried.json()["reference"]

    assert _bookings_for(email) == 1
    assert _seats(bookable_flight_id) == seats_before - payload["seats"]


def test_slow_database_delays_search_but_returns_correct_results(api):
    baseline = api.get(SEARCH_URL).json()

    with database_fault(delay_seconds=SLOW_QUERY_SECONDS, when=SEARCH_STATEMENT) as fault:
        started = time.perf_counter()
        response = api.get(SEARCH_URL)
        elapsed = time.perf_counter() - started

    assert fault.faulted == 1
    assert elapsed >= SLOW_QUERY_SECONDS
    assert response.status_code == 200
    assert [f["flight_id"] for f in response.json()] == [f["flight_id"] for f in baseline]


def test_slow_database_booking_still_decrements_seats_once(api, bookable_flight_id):
    email = _unique_email()
    seats_before = _seats(bookable_flight_id)

    with database_fault(delay_seconds=0.1, when=statement_starts_with("UPDATE flights")):
        response = api.post("/bookings", json=_booking_payload(bookable_flight_id, email), headers=auth_headers())

    assert response.status_code == 201, response.text
    assert response.json()["seats"] == 2
    assert _seats(bookable_flight_id) == seats_before - 2
    assert _bookings_for(email) == 1


# --------------------------------------------------------------------------
# Former known gaps, now fixed.
# --------------------------------------------------------------------------


def test_database_outage_is_a_retryable_503(api, bookable_flight_id):
    """KG-RES-01 fixed: an outage is 503 + Retry-After, not a generic 500."""
    with database_fault(fail=True, when=SEARCH_STATEMENT):
        search = api.get(SEARCH_URL)
    with database_fault(fail=True, when=statement_starts_with("INSERT INTO bookings")):
        booking = api.post(
            "/bookings", json=_booking_payload(bookable_flight_id, _unique_email()), headers=auth_headers()
        )

    for response in (search, booking):
        assert response.status_code == 503
        assert response.json()["error_code"] == "DATABASE_UNAVAILABLE"
        assert int(response.headers["retry-after"]) > 0


@pytest.mark.parametrize("path", ["/airports", "/airlines", "/flights", SEARCH_URL])
def test_every_read_of_the_main_journey_answers_503_in_an_outage(api, path):
    with database_fault(fail=True, when=statement_starts_with("SELECT")):
        response = api.get(path, headers={"X-Request-ID": "req-res-read"})
    assert response.status_code == 503
    assert response.json() == {
        "detail": "The database is temporarily unavailable. Retry later.",
        "error_code": "DATABASE_UNAVAILABLE",
        "request_id": "req-res-read",
    }
    assert api.get(path).status_code == 200


@pytest.mark.parametrize("path", ["/flights", "/flights/search", "/search/flights"])
def test_flight_reads_document_their_503(path):
    declared = app.openapi()["paths"][path]["get"]["responses"]["503"]
    assert declared["content"]["application/json"]["schema"] == {"$ref": "#/components/schemas/ErrorEnvelope"}


@pytest.mark.parametrize("path", ["/airports", "/airlines", "/flights", SEARCH_URL])
def test_database_that_refuses_connections_answers_503(api, path):
    """The real driver and pool against a local port nobody listens on."""
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    dead = create_engine(f"postgresql+psycopg://nobody@127.0.0.1:{port}/none", connect_args={"connect_timeout": 2})

    def _dead_session():
        with Session(dead) as session:
            yield session

    previous = app.dependency_overrides.get(get_db)
    app.dependency_overrides[get_db] = _dead_session
    try:
        response = api.get(path)
    finally:
        if previous is None:
            app.dependency_overrides.pop(get_db)
        else:
            app.dependency_overrides[get_db] = previous
        dead.dispose()

    assert response.status_code == 503
    assert response.json()["error_code"] == "DATABASE_UNAVAILABLE"
    assert str(port) not in response.text


def test_business_requests_set_a_statement_timeout(api):
    """KG-RES-02 fixed (P2-8): business transactions start with the engine's timeouts on PostgreSQL."""
    with app_session() as db:
        on_postgres = db.get_bind().dialect.name == "postgresql"
    with database_fault(delay_seconds=SLOW_QUERY_SECONDS, when=SEARCH_STATEMENT) as fault:
        response = api.get(SEARCH_URL)

    assert response.status_code == 200
    bounded = [s for s in fault.statements if "set_config('statement_timeout'" in s]
    # SQLite (offline runs) has no statement timeout to set.
    assert bool(bounded) == on_postgres
    if on_postgres:
        assert all("idle_in_transaction_session_timeout" in s for s in bounded)
