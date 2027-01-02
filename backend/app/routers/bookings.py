import hashlib
import json
import secrets
import threading
import time
from collections import OrderedDict
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from app.core.timeutil import as_naive_utc, isoformat_utc, utc_now
from app.core.errors import unprocessable
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from app.core.ancillaries import calculate_ancillary_breakdown, get_ancillary_catalog
from app.core.auth import User, get_current_user
from app.domains.airline.defects import DefectType, get_active_defect
from app.core.ownership import assert_owner_or_role
from app.core.production_safety import is_production_runtime
from app.db.database import get_db
from app.models.booking import Booking
from app.models.flight import Flight
from app.models.payment import Payment
from app.schemas.booking import AncillaryCatalog, BookingCancelResponse, BookingCreate, BookingResponse
from app.schemas.common import ErrorDetail

# 403, not 503: the action is turned off here; retrying later will not help.
_TURNED_OFF_RESPONSES: dict[int | str, dict[str, Any]] = {
    403: {"model": ErrorDetail, "description": "Turned off on this deployment (not a temporary outage)."}
}

router = APIRouter(prefix="/bookings", tags=["bookings"])

# Ownership (roadmap P1-2): a caller may read or change only their own booking
# unless their role is listed here. The app defines no airline staff or agent
# role, so only admin may cancel or pay another user's booking. qa_engineer may
# read any booking and its payment as the support / verification persona
# (tests/security/test_auth_rbac_idor.py). A booking the caller may not see
# answers 404 "Booking not found", the same as a missing one.
BOOKING_READ_ROLES = frozenset({"admin", "qa_engineer"})
BOOKING_WRITE_ROLES = frozenset({"admin"})


def assert_booking_access(user: User, booking: Booking, privileged_roles: frozenset[str]) -> None:
    """Raise 404 unless ``user`` owns ``booking`` or holds one of ``privileged_roles``."""
    assert_owner_or_role(
        user,
        booking.owner_user_id,
        privileged_roles=privileged_roles,
        not_found_detail="Booking not found",
    )


def assert_not_departed(flight: Flight | None, action: str) -> None:
    """Raise 409 once the flight's departure time has passed; until then it can be ``action``."""
    if flight is not None and as_naive_utc(flight.departure_time) <= as_naive_utc(utc_now()):
        raise HTTPException(status_code=409, detail=f"Flight has departed and can no longer be {action}")


# Booking references keep the documented QAH-XXXXXXXX format (the column is
# 12 characters and the UI matches ^QAH-[A-F0-9]{8}$), so a clash is rare but
# possible: a new reference is drawn instead of failing the request.
BOOKING_REFERENCE_ATTEMPTS = 5


def _new_booking_reference() -> str:
    return "QAH-" + secrets.token_hex(4).upper()


IDEMPOTENCY_KEY_DESCRIPTION = (
    "Optional. Repeating a request with the same key and the same body returns the "
    "original 201 response without creating a second record; the same key with a "
    "different body is rejected with 422. Best effort: keys are kept in memory per "
    "server instance for 24 hours and are lost on restart (the backend runs as "
    "serverless functions), so a retry that reaches another instance may create a "
    "second record."
)


class IdempotencyStore:
    """Remembers the 201 response of POSTs sent with an ``Idempotency-Key``.

    Entries are keyed by (endpoint, user id, key) and kept in process memory
    for ``ttl_seconds``: they are per instance and are lost on restart. Only
    successful responses are stored, so a failed request can be retried with
    the same key.
    """

    _IN_FLIGHT = object()

    def __init__(self, ttl_seconds: float = 24 * 3600, max_entries: int = 10_000) -> None:
        self.ttl_seconds = ttl_seconds
        self.max_entries = max_entries
        self._lock = threading.Lock()
        self._entries: "OrderedDict[tuple, tuple[str, Any, float]]" = OrderedDict()

    @staticmethod
    def fingerprint(payload: BaseModel) -> str:
        body = json.dumps(payload.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(body.encode()).hexdigest()

    def begin(self, scope: str, user_id: int, key: str, fingerprint: str) -> Any | None:
        """Returns the stored response to replay, or ``None`` after reserving the key."""
        entry_key = (scope, user_id, key)
        now = time.monotonic()
        with self._lock:
            entry = self._entries.get(entry_key)
            if entry and now - entry[2] > self.ttl_seconds:
                del self._entries[entry_key]
                entry = None
            if entry:
                stored_fingerprint, response, _ = entry
                if stored_fingerprint != fingerprint:
                    raise unprocessable(
                        "Idempotency-Key was already used with a different request body",
                        loc=("header", "Idempotency-Key"),
                    )
                if response is self._IN_FLIGHT:
                    raise HTTPException(
                        status_code=409,
                        detail="A request with this Idempotency-Key is still being processed",
                    )
                return response
            self._entries[entry_key] = (fingerprint, self._IN_FLIGHT, now)
            while len(self._entries) > self.max_entries:
                self._entries.popitem(last=False)
            return None

    def complete(self, scope: str, user_id: int, key: str, fingerprint: str, response: Any) -> None:
        with self._lock:
            self._entries[(scope, user_id, key)] = (fingerprint, response, time.monotonic())

    def release(self, scope: str, user_id: int, key: str) -> None:
        with self._lock:
            entry = self._entries.get((scope, user_id, key))
            if entry and entry[1] is self._IN_FLIGHT:
                del self._entries[(scope, user_id, key)]

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()


idempotency_store = IdempotencyStore()


def idempotent_create(scope: str, key: str | None, user: User, payload: BaseModel, create):
    """Runs ``create()`` (which returns a JSON-ready dict) at most once per key."""
    if key is None:
        return create()
    fingerprint = IdempotencyStore.fingerprint(payload)
    stored = idempotency_store.begin(scope, user.id, key, fingerprint)
    if stored is not None:
        return JSONResponse(status_code=201, content=stored, headers={"Idempotent-Replayed": "true"})
    try:
        response = create()
    except BaseException:
        idempotency_store.release(scope, user.id, key)
        raise
    idempotency_store.complete(scope, user.id, key, fingerprint, response)
    return response


@router.get("/ancillaries/catalog", response_model=AncillaryCatalog)
async def get_ancillaries_catalog():
    """Retrieve catalog of available ancillary options (baggage, seating, meals)."""
    return get_ancillary_catalog()


@router.post(
    "",
    response_model=BookingResponse,
    status_code=201,
    responses={
        **_TURNED_OFF_RESPONSES,
        409: {
            "model": ErrorDetail,
            "description": "The flight has departed or has too few seats, or the first request with this "
            "Idempotency-Key is still running.",
        },
    },
)
def create_booking(
    payload: BookingCreate,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    idempotency_key: str | None = Header(
        default=None,
        alias="Idempotency-Key",
        min_length=1,
        max_length=255,
        description=IDEMPOTENCY_KEY_DESCRIPTION,
    ),
):
    """Book seats on a flight that has not departed. Send an Idempotency-Key header to make client retries safe."""
    if is_production_runtime() and current_user.email != "passenger@qahub.io":
        raise HTTPException(status_code=403, detail="Booking is disabled until production authentication is configured")
    return idempotent_create(
        "POST /bookings",
        idempotency_key,
        current_user,
        payload,
        lambda: _create_booking(payload, request, current_user, db),
    )


def _create_booking(payload: BookingCreate, request: Request, current_user: User, db: Session) -> dict:
    active_defect = get_active_defect(request)

    # Row lock: concurrent bookings for one flight queue here, so the seat check
    # and decrement below are atomic (sync routes now run in the threadpool).
    flight = db.get(Flight, payload.flight_id, with_for_update=True)
    if not flight or not flight.active:
        raise HTTPException(status_code=404, detail="Flight not found")
    assert_not_departed(flight, "booked")

    # Defect Hook: OVERBOOKING_RACE bypasses the seat availability check, so
    # the booking is accepted (201 instead of 409). The defect shows in the
    # response only: the stored seat count stops at 0 instead of going
    # negative, which the flights CHECK constraint would refuse.
    if active_defect and active_defect.id == DefectType.OVERBOOKING_RACE.value:
        flight.available_seats = max(0, flight.available_seats - payload.seats)
    else:
        if flight.available_seats < payload.seats:
            raise HTTPException(status_code=409, detail="Insufficient seat availability")
        flight.available_seats -= payload.seats

    # Calculate itemized ancillary charges
    try:
        ancillary_total, breakdown = calculate_ancillary_breakdown(
            baggage_tier=payload.ancillaries.baggage_tier,
            seat_preference=payload.ancillaries.seat_preference,
            meal_preference=payload.ancillaries.meal_preference,
            seats=payload.seats,
        )
    except ValueError as err:
        raise unprocessable(str(err), loc=("body", "ancillaries"))

    base_fare = round(float(flight.base_price) * payload.seats, 2)

    # Defect Hook: CALCULATION_DRIFT distorts price arithmetic
    if active_defect and active_defect.id == DefectType.CALCULATION_DRIFT.value:
        total = round(base_fare * 1.35 + 49.99 + ancillary_total, 2)
    else:
        total = round(base_fare + ancillary_total, 2)

    for _ in range(BOOKING_REFERENCE_ATTEMPTS):
        booking = Booking(
            reference=_new_booking_reference(),
            flight_id=flight.id,
            passenger_name=payload.passenger_name,
            passenger_email=payload.passenger_email,
            owner_user_id=current_user.id,
            seats=payload.seats,
            base_fare=base_fare,
            ancillary_amount=ancillary_total,
            total_amount=total,
            status="CONFIRMED",
            ancillaries=breakdown,
        )
        try:
            # Savepoint: a reference clash undoes only this insert, not the
            # seat decrement or the flight row lock taken above.
            with db.begin_nested():
                db.add(booking)
        except IntegrityError as err:
            if "reference" not in str(err.orig).lower():
                raise
            continue
        break
    else:
        db.rollback()
        raise HTTPException(status_code=503, detail="Could not allocate a booking reference, please retry")
    db.commit()
    db.refresh(booking)
    return BookingResponse.model_validate(booking).model_dump(mode="json")


@router.get("/{booking_id}", response_model=BookingResponse)
def get_booking_by_id(
    booking_id: int,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    active_defect = get_active_defect(request)
    booking = db.get(Booking, booking_id)
    if not booking:
        raise HTTPException(status_code=404, detail="Booking not found")

    assert_booking_access(current_user, booking, BOOKING_READ_ROLES)

    # Defect Hook: SCHEMA_CONTRACT_VIOLATION intentionally violates OpenAPI schema
    if active_defect and active_defect.id == DefectType.SCHEMA_CONTRACT_VIOLATION.value:
        return JSONResponse(
            status_code=200,
            content={
                "id": str(booking.id),  # type drift
                # Omit required passenger_email field
                "reference": booking.reference,
                "flight_id": booking.flight_id,
                "passenger_name": booking.passenger_name,
                "seats": booking.seats,
                "total_amount": float(booking.total_amount),
                "status": booking.status,
                "created_at": isoformat_utc(booking.created_at) if booking.created_at else None,
            },
        )

    return BookingResponse.model_validate(booking)


@router.get("/reference/{reference}", response_model=BookingResponse)
def get_booking_by_reference(
    reference: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    booking = db.execute(select(Booking).where(Booking.reference == reference.upper())).scalar_one_or_none()
    if not booking:
        raise HTTPException(status_code=404, detail="Booking not found")
    assert_booking_access(current_user, booking, BOOKING_READ_ROLES)
    return booking


@router.post(
    "/{booking_id}/cancel",
    response_model=BookingCancelResponse,
    responses={409: {"model": ErrorDetail, "description": "Already cancelled, or the flight has departed."}},
)
def cancel_booking(
    booking_id: int,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Cancel a booking before departure, release its seats and refund a payment."""
    # Row lock: overlapping cancellations of one booking run one at a time, so
    # the CANCELLED check and the seat restore below are atomic.
    booking = db.get(Booking, booking_id, with_for_update=True)
    if not booking:
        raise HTTPException(status_code=404, detail="Booking not found")

    assert_booking_access(current_user, booking, BOOKING_WRITE_ROLES)

    if booking.status == "CANCELLED":
        raise HTTPException(status_code=409, detail="Booking is already cancelled")

    flight = db.get(Flight, booking.flight_id, with_for_update=True)
    assert_not_departed(flight, "cancelled")
    seats_to_release = booking.seats

    # Restore seat inventory on flight, never past its capacity: a booking
    # accepted by the OVERBOOKING_RACE simulation took fewer seats than it holds.
    if flight:
        flight.available_seats = min(flight.total_seats, max(0, flight.available_seats + seats_to_release))

    prev_status = booking.status
    booking.status = "CANCELLED"

    # Check payment status to issue refund if already paid. A booking can hold
    # several payments (failed attempts before a successful retry).
    payment = db.execute(
        select(Payment)
        .where(Payment.booking_id == booking.id, Payment.status.in_(["PAID", "AUTHORIZED"]))
        .order_by(Payment.id.desc())
        .limit(1)
    ).scalar_one_or_none()

    refund_status = "NOT_APPLICABLE"
    refund_amount = 0.0

    if payment and payment.status in ["PAID", "AUTHORIZED"]:
        payment.status = "REFUNDED"
        refund_status = "REFUNDED"
        # Refund what was actually charged; it can differ from the fare (e.g. CALCULATION_DRIFT).
        refund_amount = float(payment.amount)

    db.commit()

    return BookingCancelResponse(
        booking_id=booking.id,
        reference=booking.reference,
        previous_status=prev_status,
        current_status="CANCELLED",
        seats_released=seats_to_release,
        refund_status=refund_status,
        refund_amount=refund_amount,
    )
