from datetime import datetime

from sqlalchemy import Boolean, CheckConstraint, DateTime, ForeignKey, Index, Integer, Numeric, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.core.timeutil import utc_now
from app.db.database import Base


class Flight(Base):
    __tablename__ = "flights"
    # Composite search index created by migration f2a3b4c5d6e7. The unique
    # flight instance key and the first two CHECKs come from migration
    # c8d9e0f1a2b3, the seat range CHECK from a9b0c1d2e3f4 (all NOT VALID on
    # PostgreSQL). routers/bookings.py keeps available_seats in range, also
    # when it simulates the OVERBOOKING_RACE defect.
    __table_args__ = (
        Index("ix_flights_route_departure", "origin_id", "destination_id", "departure_time"),
        UniqueConstraint("flight_number", "departure_time", name="uq_flights_flight_number_departure_time"),
        CheckConstraint("total_seats >= 0", name="ck_flights_total_seats_non_negative"),
        CheckConstraint("base_price >= 0", name="ck_flights_base_price_non_negative"),
        CheckConstraint(
            "available_seats >= 0 AND available_seats <= total_seats",
            name="ck_flights_available_seats_within_capacity",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)

    flight_number: Mapped[str] = mapped_column(
        String(10),
        index=True,
    )

    airline_id: Mapped[int] = mapped_column(
        ForeignKey("airlines.id"),
        index=True,
    )

    origin_id: Mapped[int] = mapped_column(
        ForeignKey("airports.id"),
        index=True,
    )

    destination_id: Mapped[int] = mapped_column(
        ForeignKey("airports.id"),
        index=True,
    )

    departure_time: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    arrival_time: Mapped[datetime] = mapped_column(DateTime(timezone=True))

    duration_minutes: Mapped[int] = mapped_column(Integer)

    total_seats: Mapped[int] = mapped_column(Integer)
    available_seats: Mapped[int] = mapped_column(Integer)

    base_price: Mapped[float] = mapped_column(Numeric(10, 2))

    active: Mapped[bool] = mapped_column(
        Boolean,
        default=True,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
    )
