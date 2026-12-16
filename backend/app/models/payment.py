from datetime import datetime
from decimal import Decimal
from enum import Enum

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, Numeric, String, text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.timeutil import utc_now
from app.db.database import Base
from app.models._constraints import one_of


class PaymentMethod(str, Enum):
    CASH = "CASH"
    CREDIT_CARD = "CREDIT_CARD"
    CREDIT_CARD_3DS = "CREDIT_CARD_3DS"
    DEBIT_CARD = "DEBIT_CARD"
    EASY_PAY = "EASY_PAY"
    UPI = "UPI"
    WALLET = "WALLET"


class PaymentStatus(str, Enum):
    PENDING = "PENDING"
    PROCESSING = "PROCESSING"
    AUTHENTICATED = "AUTHENTICATED"
    PAID = "PAID"
    FAILED = "FAILED"
    DECLINED = "DECLINED"
    CANCELLED = "CANCELLED"
    TIMEOUT = "TIMEOUT"
    # Written by POST /bookings/{id}/cancel when a paid booking is refunded
    # (routers/bookings.py); it was missing from this enum.
    REFUNDED = "REFUNDED"


class ThreeDSStatus(str, Enum):
    NOT_REQUIRED = "NOT_REQUIRED"
    PENDING = "PENDING"
    SUCCESS = "SUCCESS"
    FAILED = "FAILED"
    TIMEOUT = "TIMEOUT"
    CANCELLED = "CANCELLED"


class AuthorizationStatus(str, Enum):
    """Every value routers/payments.py writes to payments.authorization_status."""

    PENDING = "PENDING"
    AUTHORIZED = "AUTHORIZED"
    DECLINED = "DECLINED"
    CANCELLED = "CANCELLED"


# A payment in one of these states blocks another attempt for the same booking
# (routers/payments.py ACTIVE_PAYMENT_STATUSES; a test keeps them equal).
# "AUTHORIZED" is an authorization_status value the router also lists.
ACTIVE_PAYMENT_STATUSES = (
    PaymentStatus.PENDING.value,
    PaymentStatus.PROCESSING.value,
    PaymentStatus.AUTHENTICATED.value,
    PaymentStatus.PAID.value,
    "AUTHORIZED",
)
ACTIVE_PAYMENT_WHERE = "status IN ({})".format(", ".join(f"'{s}'" for s in ACTIVE_PAYMENT_STATUSES))


class Payment(Base):
    __tablename__ = "payments"
    # CHECKs from migration c8d9e0f1a2b3 (NOT VALID on PostgreSQL).
    __table_args__ = (
        CheckConstraint("amount > 0", name="ck_payments_amount_positive"),
        CheckConstraint("retry_count >= 0", name="ck_payments_retry_count_non_negative"),
        CheckConstraint(one_of("method", [m.value for m in PaymentMethod]), name="ck_payments_method"),
        CheckConstraint(one_of("status", [s.value for s in PaymentStatus]), name="ck_payments_status"),
        CheckConstraint(
            one_of("three_ds_status", [s.value for s in ThreeDSStatus]), name="ck_payments_three_ds_status"
        ),
        CheckConstraint(
            one_of("authorization_status", [s.value for s in AuthorizationStatus]),
            name="ck_payments_authorization_status",
        ),
        # At most one active payment per booking (migration c4d5e6f7a8b9, roadmap P1-4).
        Index(
            "uq_payments_one_active_per_booking",
            "booking_id",
            unique=True,
            postgresql_where=text(ACTIVE_PAYMENT_WHERE),
            sqlite_where=text(ACTIVE_PAYMENT_WHERE),
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)

    booking_id: Mapped[int] = mapped_column(
        ForeignKey("bookings.id"),
        index=True,
    )

    amount: Mapped[Decimal] = mapped_column(
        Numeric(10, 2)
    )

    currency: Mapped[str] = mapped_column(
        String(3),
        default="EUR",
    )

    method: Mapped[str] = mapped_column(
        String(30)
    )

    status: Mapped[str] = mapped_column(
        String(30),
        default=PaymentStatus.PENDING.value,
        index=True,
    )

    three_ds_required: Mapped[bool] = mapped_column(
        default=False
    )

    three_ds_status: Mapped[str] = mapped_column(
        String(30),
        default=ThreeDSStatus.NOT_REQUIRED.value,
    )

    authorization_status: Mapped[str] = mapped_column(
        String(30),
        default="PENDING",
    )

    transaction_reference: Mapped[str | None] = mapped_column(
        String(80),
        nullable=True,
    )

    provider_reference: Mapped[str | None] = mapped_column(
        String(80),
        nullable=True,
    )

    failure_code: Mapped[str | None] = mapped_column(
        String(50),
        nullable=True,
    )

    failure_reason: Mapped[str | None] = mapped_column(
        String(255),
        nullable=True,
    )

    retry_count: Mapped[int] = mapped_column(
        default=0
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime,
        default=utc_now,
    )

    updated_at: Mapped[datetime] = mapped_column(
        DateTime,
        default=utc_now,
        onupdate=utc_now,
    )