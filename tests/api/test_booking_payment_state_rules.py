"""Booking and payment state rules (roadmap P1-4) and booking-reference clashes (P1-10)."""

import uuid
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.models.flight import Flight
from app.routers import bookings as bookings_router
from app.routers.bookings import IdempotencyStore
from app.schemas.payment import PaymentCreate
from tests.conftest import authenticated


def _flight(db_session: Session) -> Flight:
    flight = db_session.query(Flight).filter(Flight.active.is_(True), Flight.available_seats > 5).first()
    assert flight is not None
    return flight


def _booking_body(flight_id: int, seats: int = 1) -> dict:
    return {
        "flight_id": flight_id,
        "passenger_name": "State Rules",
        "passenger_email": "state.rules@qahub.io",
        "seats": seats,
    }


def _book(client, db_session: Session, headers: dict | None = None) -> dict:
    with authenticated(client):
        resp = client.post("/bookings", json=_booking_body(_flight(db_session).id), headers=headers or {})
    assert resp.status_code == 201, resp.text
    return resp.json()


def _pay(client, body: dict, headers: dict | None = None):
    with authenticated(client):
        return client.post("/payments", json=body, headers=headers or {})


def _key() -> dict:
    return {"Idempotency-Key": f"test-{uuid.uuid4()}"}


def test_cancelled_booking_cannot_be_paid(client, db_session):
    booking = _book(client, db_session)
    with authenticated(client):
        assert client.post(f"/bookings/{booking['id']}/cancel").status_code == 200

    resp = _pay(client, {"booking_id": booking["id"], "method": "CASH"})

    assert resp.status_code == 409
    assert resp.json()["detail"] == "Booking cannot be paid in status CANCELLED; only CONFIRMED bookings can be paid"
    with authenticated(client):
        assert client.get(f"/bookings/{booking['id']}").json()["status"] == "CANCELLED"


def test_failed_payment_does_not_block_retry(client, db_session):
    booking = _book(client, db_session)
    failed = _pay(client, {"booking_id": booking["id"], "method": "CREDIT_CARD_3DS", "three_ds_result": "FAILED"})
    assert failed.status_code == 201
    assert failed.json()["status"] == "FAILED"

    retry = _pay(client, {"booking_id": booking["id"], "method": "CASH"})

    assert retry.status_code == 201, retry.text
    assert retry.json()["status"] == "PAID"
    assert retry.json()["retry_count"] == 1
    with authenticated(client):
        assert client.get(f"/bookings/{booking['id']}").json()["status"] == "PAID"
        latest = client.get(f"/payments/{booking['id']}")
    assert latest.status_code == 200
    assert latest.json()["id"] == retry.json()["id"]

    # A successful payment still blocks a second one.
    again = _pay(client, {"booking_id": booking["id"], "method": "UPI"})
    assert again.status_code == 409


def test_cancel_after_failed_then_paid_refunds_the_paid_attempt(client, db_session):
    booking = _book(client, db_session)
    _pay(client, {"booking_id": booking["id"], "method": "CREDIT_CARD_3DS", "three_ds_result": "TIMEOUT"})
    assert _pay(client, {"booking_id": booking["id"], "method": "CASH"}).status_code == 201

    with authenticated(client):
        cancel = client.post(f"/bookings/{booking['id']}/cancel")

    assert cancel.status_code == 200
    assert cancel.json()["refund_status"] == "REFUNDED"


def test_booking_idempotent_replay_returns_original_without_duplicate(client, db_session):
    flight = _flight(db_session)
    seats_before = flight.available_seats
    headers = _key()

    with authenticated(client):
        first = client.post("/bookings", json=_booking_body(flight.id), headers=headers)
        replay = client.post("/bookings", json=_booking_body(flight.id), headers=headers)

    assert first.status_code == 201
    assert replay.status_code == 201
    assert replay.json() == first.json()
    assert replay.headers.get("Idempotent-Replayed") == "true"
    db_session.refresh(flight)
    assert flight.available_seats == seats_before - 1


def test_booking_idempotency_key_with_different_body_is_rejected(client, db_session):
    flight = _flight(db_session)
    headers = _key()
    with authenticated(client):
        first = client.post("/bookings", json=_booking_body(flight.id, seats=1), headers=headers)
        mismatch = client.post("/bookings", json=_booking_body(flight.id, seats=2), headers=headers)

    assert first.status_code == 201
    assert mismatch.status_code == 422
    assert mismatch.json()["detail"][0]["loc"] == ["header", "Idempotency-Key"]


def test_booking_without_idempotency_key_keeps_creating_new_bookings(client, db_session):
    first = _book(client, db_session)
    second = _book(client, db_session)
    assert first["id"] != second["id"]


def test_payment_idempotent_replay_and_mismatch(client, db_session):
    booking = _book(client, db_session)
    headers = _key()
    body = {"booking_id": booking["id"], "method": "CASH"}

    first = _pay(client, body, headers)
    replay = _pay(client, body, headers)
    mismatch = _pay(client, {"booking_id": booking["id"], "method": "UPI"}, headers)

    assert first.status_code == 201
    assert replay.status_code == 201
    assert replay.json() == first.json()
    assert replay.headers.get("Idempotent-Replayed") == "true"
    assert mismatch.status_code == 422


def test_failed_request_does_not_store_its_idempotency_key(client, db_session):
    booking = _book(client, db_session)
    with authenticated(client):
        client.post(f"/bookings/{booking['id']}/cancel")
    headers = _key()
    body = {"booking_id": booking["id"], "method": "CASH"}

    assert _pay(client, body, headers).status_code == 409
    # Not replayed as a success, and the key was released rather than left in flight.
    assert _pay(client, body, headers).status_code == 409
    assert _pay(client, body, headers).json()["detail"].startswith("Booking cannot be paid")


def test_idempotency_store_rejects_concurrent_duplicate():
    store = IdempotencyStore()
    fingerprint = IdempotencyStore.fingerprint(PaymentCreate(booking_id=1, method="CASH"))
    assert store.begin("POST /payments", 1, "k", fingerprint) is None

    with pytest.raises(HTTPException) as exc:
        store.begin("POST /payments", 1, "k", fingerprint)
    assert exc.value.status_code == 409

    # Keys are scoped per user.
    assert store.begin("POST /payments", 2, "k", fingerprint) is None


def _fp(method="CASH"):
    return IdempotencyStore.fingerprint(PaymentCreate(booking_id=1, method=method))


def test_idempotency_store_caps_at_10000_entries_and_evicts_oldest():
    store = IdempotencyStore()
    assert store.max_entries == 10_000
    fingerprint = _fp()
    for i in range(10_001):
        assert store.begin("POST /payments", 1, f"k{i}", fingerprint) is None
        store.complete("POST /payments", 1, f"k{i}", fingerprint, {"id": i})

    assert len(store._entries) == 10_000
    # The newest key still replays; the oldest was evicted, so it is reserved afresh.
    assert store.begin("POST /payments", 1, "k10000", fingerprint) == {"id": 10_000}
    assert store.begin("POST /payments", 1, "k0", fingerprint) is None


def test_idempotency_store_eviction_with_small_cap():
    store = IdempotencyStore(max_entries=2)
    fingerprint = _fp()
    for key in ("a", "b", "c"):
        store.begin("POST /payments", 1, key, fingerprint)
        store.complete("POST /payments", 1, key, fingerprint, {"key": key})

    assert [k[2] for k in store._entries] == ["b", "c"]
    assert store.begin("POST /payments", 1, "c", fingerprint) == {"key": "c"}


def test_idempotency_store_entries_expire_after_24_hours(monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(bookings_router, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    store = IdempotencyStore()
    assert store.ttl_seconds == 24 * 3600
    fingerprint = _fp()
    store.begin("POST /payments", 1, "k", fingerprint)
    store.complete("POST /payments", 1, "k", fingerprint, {"id": 1})

    clock[0] += 24 * 3600
    assert store.begin("POST /payments", 1, "k", fingerprint) == {"id": 1}

    clock[0] += 1
    # Expired: a different body is no longer rejected and the key is reserved again.
    assert store.begin("POST /payments", 1, "k", _fp("UPI")) is None
    assert ("POST /payments", 1, "k") in store._entries


def test_booking_reference_collision_is_retried(client, db_session, monkeypatch):
    existing = _book(client, db_session)
    fresh = "QAH-" + uuid.uuid4().hex[:8].upper()
    references = iter([existing["reference"], existing["reference"], fresh])
    monkeypatch.setattr(bookings_router, "_new_booking_reference", lambda: next(references))
    flight = _flight(db_session)
    seats_before = flight.available_seats

    with authenticated(client):
        resp = client.post("/bookings", json=_booking_body(flight.id))

    assert resp.status_code == 201, resp.text
    assert resp.json()["reference"] == fresh
    db_session.refresh(flight)
    assert flight.available_seats == seats_before - 1


def test_booking_reference_exhaustion_returns_503_and_keeps_seats(client, db_session, monkeypatch):
    existing = _book(client, db_session)
    monkeypatch.setattr(bookings_router, "_new_booking_reference", lambda: existing["reference"])
    flight = _flight(db_session)
    seats_before = flight.available_seats

    with authenticated(client):
        resp = client.post("/bookings", json=_booking_body(flight.id))

    assert resp.status_code == 503
    db_session.refresh(flight)
    assert flight.available_seats == seats_before
