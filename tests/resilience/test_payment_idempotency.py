"""Business pilot: no duplicate synthetic charge after a lost payment acknowledgment.

Exercise the actual HTTP routes and a local test database. No live payment
provider is called. A process-local idempotency cache may replay a response,
but the database must still prevent a second charge if that cache is lost.
"""

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from decimal import Decimal
import inspect
import json
from threading import Event
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, event, select

from app.core.timeutil import utc_now
from app.main import app
from app.models.airline import Airline
from app.models.airport import Airport
from app.models.booking import Booking
from app.models.flight import Flight
from app.models.payment import Payment
from app.routers import bookings
from tests.conftest import auth_headers

from resilience.fault_injection import active_engine, app_session, statement_starts_with


def _cents(value):
    if type(value) not in (int, float, Decimal):
        return None
    try:
        cents = Decimal(str(value)) * 100
        if cents.is_finite() and cents == cents.to_integral_value() and 0 <= cents <= 1_000_000:
            return int(cents)
    except ArithmeticError:
        pass
    return None


def _integer(value):
    return value if type(value) is int and 0 <= value <= 1_000_000 else None


def _enum(value, allowed):
    return value if type(value) is str and value in allowed else None


@pytest.fixture()
def payment_observation(record_property):
    def emit(stage, **values):
        source_line = inspect.currentframe().f_back.f_lineno
        record_property(
            "payment_family_v1",
            json.dumps(
                {
                    "stage": stage,
                    "path": "tests/resilience/test_payment_idempotency.py",
                    "line": source_line,
                    "values": values,
                },
                sort_keys=True,
            ),
        )

    return emit


@pytest.fixture()
def payment_booking(api, payment_observation):
    """Reserve one seat on a disposable flight, clean up only this test's rows."""
    with app_session() as db:
        airline_id = db.scalar(select(Airline.id).order_by(Airline.id))
        origin_id, destination_id = db.scalars(select(Airport.id).order_by(Airport.id).limit(2)).all()
        departure = utc_now() + timedelta(days=30)
        flight = Flight(
            flight_number="PI" + uuid4().hex[:8].upper(),
            airline_id=airline_id,
            origin_id=origin_id,
            destination_id=destination_id,
            departure_time=departure,
            arrival_time=departure + timedelta(hours=2),
            duration_minutes=120,
            total_seats=1,
            available_seats=1,
            base_price=Decimal("249.99"),
            active=True,
        )
        db.add(flight)
        db.commit()
        flight_id = flight.id

    try:
        response = api.post(
            "/bookings",
            headers=auth_headers(),
            json={
                "flight_id": flight_id,
                "passenger_name": "Payment Pilot",
                "passenger_email": f"payment-pilot-{uuid4().hex}@synthetic.qahub.io",
                "seats": 1,
                "payment_method": "CREDIT_CARD",
            },
        )
        assert response.status_code == 201, response.text
        booking = response.json()
        assert booking["status"] == "CONFIRMED"
        payment_observation(
            "booking",
            http=response.status_code,
            seats=_integer(booking["seats"]),
            base_cents=_cents(booking["base_fare"]),
            ancillary_cents=_cents(booking["ancillary_amount"]),
            total_cents=_cents(booking["total_amount"]),
            status=_enum(booking["status"], {"CONFIRMED"}),
        )
        yield booking
    finally:
        with app_session() as db:
            bookings_for_flight = select(Booking.id).where(Booking.flight_id == flight_id)
            db.execute(delete(Payment).where(Payment.booking_id.in_(bookings_for_flight)))
            db.execute(delete(Booking).where(Booking.flight_id == flight_id))
            db.execute(delete(Flight).where(Flight.id == flight_id))
            db.commit()


def _payment_request(booking):
    return (
        {"booking_id": booking["id"], "method": "CREDIT_CARD"},
        {**auth_headers(), "Idempotency-Key": f"payment-pilot-{uuid4().hex}"},
    )


def _single_settled_payment(booking, observe=None, stage="ledger", original=None):
    """Verify the persisted business outcome independently of any HTTP replay."""
    with app_session() as db:
        rows = db.scalars(select(Payment).where(Payment.booking_id == booking["id"])).all()
        assert len(rows) == 1, "expected exactly one persisted payment for this booking"
        payment = rows[0]
        if observe is not None:
            stored = db.get(Booking, booking["id"])
            stored_flight = db.get(Flight, stored.flight_id)
            observe(
                stage,
                row_count=len(rows),
                booking_match=payment.booking_id == booking["id"],
                booking_cents=_cents(booking["total_amount"]),
                ledger_cents=_cents(payment.amount),
                persisted_booking_cents=_cents(stored.total_amount),
                currency=_enum(payment.currency, {"EUR"}),
                payment_status=_enum(payment.status, {"PAID"}),
                authorization=_enum(payment.authorization_status, {"AUTHORIZED"}),
                retry_count=_integer(payment.retry_count),
                has_refs=bool(payment.transaction_reference and payment.provider_reference),
                booking_status=_enum(stored.status, {"PAID"}),
                available_seats=_integer(stored_flight.available_seats),
                same_as_original=original is None
                or (payment.id, payment.transaction_reference, payment.provider_reference) == original,
            )
        assert payment.booking_id == booking["id"]
        assert payment.amount == Decimal(str(booking["total_amount"])), "ledger amount differs from booking total"
        assert payment.currency == "EUR"
        assert payment.status == "PAID"
        assert payment.authorization_status == "AUTHORIZED"
        assert payment.retry_count == 0
        assert payment.transaction_reference and payment.provider_reference
        stored_booking = db.get(Booking, booking["id"])
        assert stored_booking.status == "PAID"
        assert db.get(Flight, stored_booking.flight_id).available_seats == 0
        return payment.id, payment.transaction_reference, payment.provider_reference


def _response_identity(response):
    body = response.json()
    return body["id"], body["transaction_reference"], body["provider_reference"]


async def _drop_successful_payment_ack(scope, receive, _send, *, observe=None):
    """Let the real ASGI request complete, but never deliver its response."""
    assert scope["type"] == "http" and scope["method"] == "POST" and scope["path"] == "/payments"
    status = None
    completed = False

    async def discard(message):
        nonlocal status, completed
        if message["type"] == "http.response.start":
            status = message["status"]
        if message["type"] == "http.response.body" and not message.get("more_body", False):
            completed = True

    await app(scope, receive, discard)
    assert (status, completed) == (201, True), "the real app did not complete a successful payment"
    if observe is not None:
        observe("ack", http=status, completed=completed, dropped=True)
    raise httpx.ReadTimeout("synthetic loss of the payment acknowledgment")


@pytest.mark.requirement("REQ-PAY-001")
@pytest.mark.parametrize("cold_cache", [False, True], ids=["same-instance", "lost-instance-cache"])
def test_lost_payment_ack_retry_preserves_one_charge(
    api, payment_booking, monkeypatch, cold_cache, payment_observation
):
    payload, headers = _payment_request(payment_booking)

    # The first request really reaches the app and commits. The transport
    # drops its response, so the caller cannot know the original payment ID.
    async def observed_drop(scope, receive, send):
        await _drop_successful_payment_ack(scope, receive, send, observe=payment_observation)

    with pytest.raises(httpx.ReadTimeout, match="loss of the payment acknowledgment"):
        TestClient(observed_drop).post("/payments", json=payload, headers=headers)

    original = _single_settled_payment(payment_booking, payment_observation)
    if cold_cache:
        # Model a retry reaching another serverless instance. Only that
        # instance's memory is reset, not the committed booking or ledger.
        monkeypatch.setattr(bookings, "idempotency_store", bookings.IdempotencyStore())

    retry = api.post("/payments", json=payload, headers=headers)
    if cold_cache:
        assert retry.status_code == 409, retry.text
        assert retry.json()["detail"] == "Payment already exists for this booking"
        assert "Idempotent-Replayed" not in retry.headers
    else:
        assert retry.status_code == 201, retry.text
        assert retry.headers.get("Idempotent-Replayed") == "true"
        assert _response_identity(retry) == original

    payment_observation(
        "retry",
        http=retry.status_code,
        replay=retry.headers.get("Idempotent-Replayed") == "true",
        same_as_original=not cold_cache and _response_identity(retry) == original,
        cold_cache=cold_cache,
    )

    # Reconcile the unknown outcome using the normal read API. This also
    # proves the cold-instance conflict did not authorize a new charge.
    reconciled = api.get(f"/payments/{payment_booking['id']}", headers=auth_headers())
    assert reconciled.status_code == 200, reconciled.text
    assert _response_identity(reconciled) == original
    payment_observation(
        "reconcile", http=reconciled.status_code, same_as_original=_response_identity(reconciled) == original
    )
    assert _single_settled_payment(payment_booking, payment_observation, "final_ledger", original) == original


@pytest.mark.requirement("REQ-PAY-001")
def test_overlapping_same_key_payment_rejects_inflight_duplicate(api, payment_booking, payment_observation):
    """Hold the first real INSERT while a second request tries the same key."""
    payload, headers = _payment_request(payment_booking)
    engine = active_engine()
    insert_started = Event()
    allow_insert = Event()
    is_payment_insert = statement_starts_with("INSERT INTO payments")

    def pause_first_insert(_conn, _cursor, statement, _parameters, _context, _executemany):
        if is_payment_insert(statement) and not insert_started.is_set():
            insert_started.set()
            assert allow_insert.wait(timeout=20), "timed out waiting to release the synthetic INSERT"

    def pay():
        return api.post("/payments", json=payload, headers=headers)

    event.listen(engine, "before_cursor_execute", pause_first_insert)
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(pay)
            try:
                assert insert_started.wait(timeout=20), "original request never reached its payment INSERT"
                duplicate = pool.submit(pay).result(timeout=10)
            finally:
                allow_insert.set()
            accepted = first.result(timeout=20)
    finally:
        event.remove(engine, "before_cursor_execute", pause_first_insert)

    assert duplicate.status_code == 409, duplicate.text
    assert duplicate.json()["detail"] == "A request with this Idempotency-Key is still being processed"
    assert accepted.status_code == 201, accepted.text

    payment_observation(
        "overlap",
        insert_started=insert_started.is_set(),
        duplicate_http=duplicate.status_code,
        accepted_http=accepted.status_code,
    )
    original = _single_settled_payment(payment_booking, payment_observation)
    assert _response_identity(accepted) == original
    replay = pay()
    assert replay.status_code == 201, replay.text
    assert replay.headers.get("Idempotent-Replayed") == "true"
    assert _response_identity(replay) == original
    payment_observation(
        "replay",
        http=replay.status_code,
        replay=replay.headers.get("Idempotent-Replayed") == "true",
        accepted_matches=_response_identity(accepted) == original,
        same_as_original=_response_identity(replay) == original,
    )
    assert _single_settled_payment(payment_booking, payment_observation, "final_ledger", original) == original


@pytest.mark.requirement("REQ-PAY-001")
def test_payment_evidence_rejects_successful_but_drifted_charge(api, payment_booking, payment_observation):
    """Negative control: a green HTTP response must not conceal a wrong amount."""
    payload, headers = _payment_request(payment_booking)
    response = api.post(
        "/payments",
        json=payload,
        headers={**headers, "X-Simulate-Defect": "CALCULATION_DRIFT"},
    )
    assert response.status_code == 201, response.text
    payment_observation("drift_http", http=response.status_code)
    with pytest.raises(AssertionError, match="ledger amount differs"):
        _single_settled_payment(payment_booking, payment_observation, "drift_ledger")
    payment_observation("drift_detected", detected=True)
