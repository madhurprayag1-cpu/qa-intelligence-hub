from datetime import date, datetime, timedelta
from typing import Any

from sqlalchemy import select

from app.core.timeutil import as_naive_utc
from app.db.database import SessionLocal
from app.models.airline import Airline
from app.models.airport import Airport
from app.models.flight import Flight


_FLIGHT_FIELDS = (
    "flight_number",
    "airline",
    "origin",
    "destination",
    "departure",
    "duration_minutes",
    "total_seats",
    "available_seats",
    "base_price",
)
FLIGHTS: list[dict[str, Any]] = [
    dict(zip(_FLIGHT_FIELDS, row))
    for row in (
        ("A3101", "A3", "ATH", "SKG", datetime(2026, 10, 15, 9, 0), 55, 180, 142, 89.00),
        ("A3102", "A3", "SKG", "ATH", datetime(2026, 10, 15, 12, 0), 55, 180, 156, 89.00),
        ("A3205", "A3", "ATH", "LHR", datetime(2026, 10, 15, 10, 30), 245, 210, 174, 249.00),
        ("LH441", "LH", "FRA", "LHR", datetime(2026, 10, 15, 8, 15), 95, 200, 121, 159.00),
        ("LH442", "LH", "LHR", "FRA", datetime(2026, 10, 15, 14, 30), 95, 200, 98, 159.00),
        ("LH760", "LH", "FRA", "DEL", datetime(2026, 10, 15, 13, 0), 470, 280, 213, 599.00),
        ("EY201", "EY", "AUH", "LHR", datetime(2026, 10, 15, 9, 45), 440, 280, 189, 529.00),
        ("EY202", "EY", "LHR", "AUH", datetime(2026, 10, 15, 20, 0), 415, 280, 165, 529.00),
        ("AM400", "AM", "JFK", "ORD", datetime(2026, 10, 15, 11, 0), 165, 160, 117, 189.00),
        ("BA178", "BA", "LHR", "JFK", datetime(2026, 10, 15, 16, 30), 450, 300, 226, 649.00),
        ("BA179", "BA", "JFK", "LHR", datetime(2026, 10, 15, 21, 15), 425, 300, 204, 649.00),
        ("A3990", "A3", "ATH", "CDG", datetime(2026, 10, 16, 7, 30), 195, 180, 133, 199.00),
    )
]


# Reusable synthetic schedule templates used for long-range test/demo coverage.
# Each template is repeated for every calendar day in the requested window.
_SCHEDULE_TEMPLATE_FIELDS = (
    "flight_number",
    "airline",
    "origin",
    "destination",
    "hour",
    "minute",
    "duration_minutes",
    "total_seats",
    "base_price",
)
SCHEDULE_TEMPLATES = [
    dict(zip(_SCHEDULE_TEMPLATE_FIELDS, row))
    for row in (
        ("A3101", "A3", "ATH", "SKG", 9, 0, 55, 180, 89.00),
        ("A3103", "A3", "ATH", "SKG", 18, 0, 55, 180, 99.00),
        ("A3102", "A3", "SKG", "ATH", 12, 0, 55, 180, 89.00),
        ("A3104", "A3", "SKG", "ATH", 20, 30, 55, 180, 99.00),
        ("A3205", "A3", "ATH", "LHR", 10, 30, 245, 210, 249.00),
        ("A3206", "A3", "ATH", "LHR", 16, 0, 245, 210, 269.00),
        ("LH441", "LH", "FRA", "LHR", 8, 15, 95, 200, 159.00),
        ("LH443", "LH", "FRA", "LHR", 16, 0, 95, 200, 179.00),
        ("LH442", "LH", "LHR", "FRA", 14, 30, 95, 200, 159.00),
        ("LH444", "LH", "LHR", "FRA", 20, 30, 95, 200, 179.00),
        ("LH760", "LH", "FRA", "DEL", 13, 0, 470, 280, 599.00),
        ("LH761", "LH", "DEL", "FRA", 22, 0, 470, 280, 599.00),
        ("EY201", "EY", "AUH", "LHR", 9, 45, 440, 280, 529.00),
        ("EY203", "EY", "AUH", "LHR", 18, 0, 440, 280, 559.00),
        ("EY202", "EY", "LHR", "AUH", 20, 0, 415, 280, 529.00),
        ("BA178", "BA", "LHR", "JFK", 16, 30, 450, 300, 649.00),
        ("BA180", "BA", "LHR", "JFK", 21, 0, 450, 300, 679.00),
        ("BA179", "BA", "JFK", "LHR", 21, 15, 425, 300, 649.00),
        ("AM400", "AM", "JFK", "ORD", 11, 0, 165, 160, 189.00),
        ("AM402", "AM", "JFK", "ORD", 18, 0, 165, 160, 209.00),
        ("AM401", "AM", "ORD", "JFK", 8, 0, 165, 160, 189.00),
        ("A3990", "A3", "ATH", "CDG", 7, 30, 195, 180, 199.00),
        ("A3991", "A3", "CDG", "ATH", 12, 0, 195, 180, 199.00),
    )
]


def generate_schedule_flights(start_date, end_date, first_day_index=0):
    """Generate deterministic daily flight instances for a bounded test-data window.

    ``first_day_index`` is the day number of ``start_date`` in the seat and
    price variation; the default 0 is what the frozen migrations use.
    """
    if end_date < start_date:
        raise ValueError("end_date must be on or after start_date")

    current = start_date
    day_index = first_day_index
    while current <= end_date:
        for template_index, template in enumerate(SCHEDULE_TEMPLATES):
            departure = datetime(
                current.year,
                current.month,
                current.day,
                template["hour"],
                template["minute"],
            )
            # Deterministic seat variation prevents every historical/future day from
            # looking identical while remaining reproducible across CI environments.
            sold = (day_index * 17 + template_index * 11) % 95
            available_seats = max(1, template["total_seats"] - sold)
            yield {
                "flight_number": template["flight_number"],
                "airline": template["airline"],
                "origin": template["origin"],
                "destination": template["destination"],
                "departure": departure,
                "duration_minutes": template["duration_minutes"],
                "total_seats": template["total_seats"],
                "available_seats": available_seats,
                "base_price": template["base_price"] + ((day_index + template_index) % 5) * 5.0,
            }
        current += timedelta(days=1)
        day_index += 1


# Days ahead of today that every seed run makes sure have scheduled flights.
# The frozen migrations f2a3b4c5d6e7/f3b4c5d6e7f8 load 2024-12-14 .. 2029-12-14
# only, so without this a search for "tomorrow" finds nothing after 2029-12-13.
# While the window is inside the migration window (until 2028-12-14) every row
# already exists and a seed run inserts nothing.
ROLLING_SCHEDULE_DAYS = 365
# First day of the migrations' window. Rolling rows count their seat and price
# variation from it, so a rolling row is the same row the migrations load for
# that day, whichever day the seed runs.
SCHEDULE_ORIGIN = date(2024, 12, 14)


def rolling_schedule_window(today: date | None = None) -> tuple[date, date]:
    """First and last day (inclusive) of the rolling schedule: tomorrow .. today + ROLLING_SCHEDULE_DAYS."""
    today = today or date.today()
    return today + timedelta(days=1), today + timedelta(days=ROLLING_SCHEDULE_DAYS)


def get_id(db, model, code: str) -> int:
    record = db.execute(select(model).where(model.code == code)).scalar_one()

    return record.id


def _seed_rolling_schedule(db, today: date | None) -> None:
    """Insert the rolling window's schedule rows that are missing; never touch existing rows."""
    start, end = rolling_schedule_window(today)
    # Departures compared as naive UTC: the driver returns aware values from a
    # timestamptz column and naive ones from a timestamp column (P2-7).
    existing = {
        (flight_number, as_naive_utc(departure))
        for flight_number, departure in db.execute(
            select(Flight.flight_number, Flight.departure_time).where(
                Flight.departure_time >= datetime(start.year, start.month, start.day),
                Flight.departure_time < datetime(end.year, end.month, end.day) + timedelta(days=1),
            )
        ).all()
    }
    ids: dict[tuple[type, str], int] = {}

    def cached_id(model, code: str) -> int:
        if (model, code) not in ids:
            ids[(model, code)] = get_id(db, model, code)
        return ids[(model, code)]

    for data in generate_schedule_flights(start, end, first_day_index=(start - SCHEDULE_ORIGIN).days):
        if (data["flight_number"], data["departure"]) in existing:
            continue
        db.add(
            Flight(
                flight_number=data["flight_number"],
                airline_id=cached_id(Airline, data["airline"]),
                origin_id=cached_id(Airport, data["origin"]),
                destination_id=cached_id(Airport, data["destination"]),
                departure_time=data["departure"],
                arrival_time=data["departure"] + timedelta(minutes=data["duration_minutes"]),
                duration_minutes=data["duration_minutes"],
                total_seats=data["total_seats"],
                available_seats=data["available_seats"],
                base_price=data["base_price"],
                active=True,
            )
        )


def seed_flights(session_factory=None, today: date | None = None) -> None:
    """Insert missing seed rows only; existing rows are never updated or deleted.

    Seeds the fixed FLIGHTS and the rolling schedule window (see
    ROLLING_SCHEDULE_DAYS); ``today`` defaults to the current date.
    """
    db = (session_factory or SessionLocal)()

    try:
        for data in FLIGHTS:
            airline_id = get_id(db, Airline, data["airline"])
            origin_id = get_id(db, Airport, data["origin"])
            destination_id = get_id(db, Airport, data["destination"])

            # Flight numbers repeat across dates. Treat a flight
            # number + scheduled departure timestamp as the instance key.
            existing = db.execute(
                select(Flight).where(
                    Flight.flight_number == data["flight_number"],
                    Flight.departure_time == data["departure"],
                )
            ).scalar_one_or_none()

            if existing is None:
                arrival = data["departure"] + timedelta(minutes=data["duration_minutes"])

                db.add(
                    Flight(
                        flight_number=data["flight_number"],
                        airline_id=airline_id,
                        origin_id=origin_id,
                        destination_id=destination_id,
                        departure_time=data["departure"],
                        arrival_time=arrival,
                        duration_minutes=data["duration_minutes"],
                        total_seats=data["total_seats"],
                        available_seats=data["available_seats"],
                        base_price=data["base_price"],
                        active=True,
                    )
                )
            # An existing flight is live data (bookings change its seats):
            # leave it exactly as it is.

        db.flush()
        _seed_rolling_schedule(db, today)
        db.commit()
        print("Flight seed completed successfully.")

    finally:
        db.close()


if __name__ == "__main__":
    seed_flights()
