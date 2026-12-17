from datetime import datetime
from enum import Enum
from typing import Any
from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Integer, JSON, Numeric, String
from sqlalchemy.orm import Mapped, mapped_column
from app.core.timeutil import utc_now
from app.db.database import Base
from app.models._constraints import one_of


class BookingStatus(str, Enum):
    """Every status the code writes to bookings.status (routers/bookings.py, routers/payments.py)."""

    CONFIRMED = "CONFIRMED"
    PAID = "PAID"
    CANCELLED = "CANCELLED"


class Booking(Base):
    __tablename__ = "bookings"
    # CHECKs from migration c8d9e0f1a2b3 (NOT VALID on PostgreSQL).
    __table_args__ = (
        CheckConstraint("seats > 0", name="ck_bookings_seats_positive"),
        CheckConstraint("base_fare >= 0", name="ck_bookings_base_fare_non_negative"),
        CheckConstraint("ancillary_amount >= 0", name="ck_bookings_ancillary_amount_non_negative"),
        CheckConstraint("total_amount >= 0", name="ck_bookings_total_amount_non_negative"),
        CheckConstraint(one_of("status", [s.value for s in BookingStatus]), name="ck_bookings_status"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    reference: Mapped[str] = mapped_column(String(12), unique=True, index=True)
    flight_id: Mapped[int] = mapped_column(ForeignKey("flights.id"), index=True)
    passenger_name: Mapped[str] = mapped_column(String(120))
    passenger_email: Mapped[str] = mapped_column(String(255))
    # FK to users.id (migration e6f7a8b9c0d1, gap-review S2).
    owner_user_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("users.id", ondelete="RESTRICT", name="fk_bookings_owner_user_id_users"),
        nullable=True,
        index=True,
    )
    seats: Mapped[int] = mapped_column(Integer, default=1)
    base_fare: Mapped[float] = mapped_column(Numeric(10, 2), default=0.0)
    ancillary_amount: Mapped[float] = mapped_column(Numeric(10, 2), default=0.0)
    total_amount: Mapped[float] = mapped_column(Numeric(10, 2))
    status: Mapped[str] = mapped_column(String(30), default="CONFIRMED", index=True)
    ancillaries: Mapped[dict[str, Any] | None] = mapped_column(JSON, default=dict, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
