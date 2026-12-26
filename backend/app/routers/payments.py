import secrets
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.defects import DefectType, get_active_defect
from app.core.auth import User, get_current_user
from app.core.production_safety import is_production_runtime
from app.db.database import get_db
from app.models.booking import Booking
from app.models.flight import Flight
from app.models.payment import (
    Payment,
    PaymentMethod,
    PaymentStatus,
    ThreeDSStatus,
)
from app.routers.bookings import (
    BOOKING_READ_ROLES,
    BOOKING_WRITE_ROLES,
    IDEMPOTENCY_KEY_DESCRIPTION,
    assert_booking_access,
    assert_not_departed,
    idempotent_create,
)
from app.schemas.common import ErrorDetail
from app.schemas.payment import PaymentCreate, PaymentResponse

# 403, not 503: the action is turned off here; retrying later will not help.
_TURNED_OFF_RESPONSES: dict[int | str, dict[str, Any]] = {
    403: {"model": ErrorDetail, "description": "Turned off on this deployment (not a temporary outage)."}
}

router = APIRouter(prefix="/payments", tags=["payments"])

# Only a CONFIRMED booking can be paid: CANCELLED bookings have released their
# seats and PAID bookings are settled.
PAYABLE_BOOKING_STATUS = "CONFIRMED"

# A payment in one of these states blocks another attempt. FAILED, DECLINED,
# CANCELLED, TIMEOUT and REFUNDED payments are finished and allow a retry.
ACTIVE_PAYMENT_STATUSES = (
    PaymentStatus.PENDING.value,
    PaymentStatus.PROCESSING.value,
    PaymentStatus.AUTHENTICATED.value,
    PaymentStatus.PAID.value,
    "AUTHORIZED",
)


@router.post(
    "",
    response_model=PaymentResponse,
    status_code=201,
    responses={
        **_TURNED_OFF_RESPONSES,
        409: {
            "model": ErrorDetail,
            "description": "The booking is already paid or cancelled, the flight has departed, or the first "
            "request with this Idempotency-Key is still running.",
        },
    },
)
def create_payment(
    payload: PaymentCreate,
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
    """Pay a CONFIRMED booking before departure. Send an Idempotency-Key header to make client retries safe."""
    if is_production_runtime() and current_user.email != "passenger@qahub.io":
        raise HTTPException(
            status_code=403, detail="Payments are disabled until production authentication is configured"
        )
    return idempotent_create(
        "POST /payments",
        idempotency_key,
        current_user,
        payload,
        lambda: _create_payment(payload, request, current_user, db),
    )


def _create_payment(payload: PaymentCreate, request: Request, current_user: User, db: Session) -> dict:
    active_defect = get_active_defect(request)

    # Defect Hook: UPSTREAM_GATEWAY_TIMEOUT simulates 504 partner gateway latency/failure
    if active_defect and active_defect.id == DefectType.UPSTREAM_GATEWAY_TIMEOUT.value:
        raise HTTPException(
            status_code=504,
            detail="Upstream payment gateway timeout",
        )

    # Row lock on the booking: concurrent payment attempts for one booking queue
    # here, so the duplicate-payment check below sees the first request's commit.
    booking = db.get(Booking, payload.booking_id, with_for_update=True)

    if not booking:
        raise HTTPException(
            status_code=404,
            detail="Booking not found",
        )
    # Ownership before any state check, so a non-owner learns nothing about
    # the booking's status or payments.
    assert_booking_access(current_user, booking, BOOKING_WRITE_ROLES)

    active_payment = db.execute(
        select(Payment.id)
        .where(
            Payment.booking_id == booking.id,
            Payment.status.in_(ACTIVE_PAYMENT_STATUSES),
        )
        .limit(1)
    ).first()

    if active_payment:
        raise HTTPException(
            status_code=409,
            detail="Payment already exists for this booking",
        )

    if booking.status != PAYABLE_BOOKING_STATUS:
        raise HTTPException(
            status_code=409,
            detail=(
                f"Booking cannot be paid in status {booking.status}; only {PAYABLE_BOOKING_STATUS} bookings can be paid"
            ),
        )

    assert_not_departed(db.get(Flight, booking.flight_id), "paid")

    previous_attempts = db.execute(select(func.count(Payment.id)).where(Payment.booking_id == booking.id)).scalar_one()

    is_3ds = payload.method == PaymentMethod.CREDIT_CARD_3DS

    # Defect Hook: CALCULATION_DRIFT injects unauthorized amount difference
    charged_amount = (
        float(booking.total_amount) + 75.50
        if active_defect and active_defect.id == DefectType.CALCULATION_DRIFT.value
        else booking.total_amount
    )

    payment = Payment(
        booking_id=booking.id,
        amount=charged_amount,
        currency="EUR",
        method=payload.method.value,
        status=PaymentStatus.PROCESSING.value,
        three_ds_required=is_3ds,
        three_ds_status=(payload.three_ds_result.value if is_3ds else ThreeDSStatus.NOT_REQUIRED.value),
        authorization_status="PENDING",
        transaction_reference=("TXN-" + secrets.token_hex(6).upper()),
        provider_reference=("PROV-" + secrets.token_hex(6).upper()),
        retry_count=previous_attempts,
    )

    # 3DS payment flow
    if is_3ds:
        if payload.three_ds_result == ThreeDSStatus.SUCCESS:
            payment.status = PaymentStatus.PAID.value
            payment.authorization_status = "AUTHORIZED"
            booking.status = "PAID"

        elif payload.three_ds_result == ThreeDSStatus.FAILED:
            payment.status = PaymentStatus.FAILED.value
            payment.authorization_status = "DECLINED"
            payment.failure_code = "3DS_AUTH_FAILED"
            payment.failure_reason = "3DS authentication failed"

        elif payload.three_ds_result == ThreeDSStatus.TIMEOUT:
            payment.status = PaymentStatus.TIMEOUT.value
            payment.authorization_status = "PENDING"
            payment.failure_code = "3DS_TIMEOUT"
            payment.failure_reason = "3DS authentication timed out"

        elif payload.three_ds_result == ThreeDSStatus.CANCELLED:
            payment.status = PaymentStatus.CANCELLED.value
            payment.authorization_status = "CANCELLED"
            payment.failure_code = "3DS_CANCELLED"
            payment.failure_reason = "Customer cancelled 3DS authentication"

        else:
            payment.status = PaymentStatus.PENDING.value

    # Non-3DS payment flow
    else:
        if payload.method == PaymentMethod.CASH:
            payment.status = PaymentStatus.PAID.value
            payment.authorization_status = "AUTHORIZED"

        elif payload.method in {
            PaymentMethod.CREDIT_CARD,
            PaymentMethod.DEBIT_CARD,
            PaymentMethod.EASY_PAY,
            PaymentMethod.UPI,
            PaymentMethod.WALLET,
        }:
            payment.status = PaymentStatus.PAID.value
            payment.authorization_status = "AUTHORIZED"

        booking.status = "PAID"

    db.add(payment)
    db.commit()
    db.refresh(payment)

    return PaymentResponse.model_validate(payment, from_attributes=True).model_dump(mode="json")


@router.get(
    "/{booking_id}",
    response_model=PaymentResponse,
    responses={404: {"model": ErrorDetail}},
)
def get_payment(
    booking_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    booking = db.get(Booking, booking_id)
    if not booking:
        raise HTTPException(status_code=404, detail="Booking not found")
    assert_booking_access(current_user, booking, BOOKING_READ_ROLES)
    # Latest attempt: a booking keeps its failed payments when a retry succeeds.
    payment = db.execute(
        select(Payment).where(Payment.booking_id == booking_id).order_by(Payment.id.desc()).limit(1)
    ).scalar_one_or_none()

    if not payment:
        raise HTTPException(
            status_code=404,
            detail="Payment not found",
        )

    return payment
