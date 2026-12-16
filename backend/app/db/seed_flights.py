from datetime import date, datetime, timedelta
from typing import Any

from sqlalchemy import select

from app.core.timeutil import as_naive_utc
from app.db.database import SessionLocal
from app.models.airline import Airline
from app.models.airport import Airport
from app.models.flight import Flight


FLIGHTS: list[dict[str, Any]] = [
    {
        "flight_number": "A3101",
        "airline": "A3",
        "origin": "ATH",
        "destination": "SKG",
        "departure": datetime(2026, 10, 15, 9, 0),
        "duration_minutes": 55,
        "total_seats": 180,
        "available_seats": 142,
        "base_price": 89.00,
    },
    {
        "flight_number": "A3102",
        "airline": "A3",
        "origin": "SKG",
        "destination": "ATH",
        "departure": datetime(2026, 10, 15, 12, 0),
        "duration_minutes": 55,
        "total_seats": 180,
        "available_seats": 156,
        "base_price": 89.00,
    },
    {
        "flight_number": "A3205",
        "airline": "A3",
        "origin": "ATH",
        "destination": "LHR",
        "departure": datetime(2026, 10, 15, 10, 30),
        "duration_minutes": 245,
        "total_seats": 210,
        "available_seats": 174,
        "base_price": 249.00,
    },
    {
        "flight_number": "LH441",
        "airline": "LH",
        "origin": "FRA",
        "destination": "LHR",
        "departure": datetime(2026, 10, 15, 8, 15),
        "duration_minutes": 95,
        "total_seats": 200,
        "available_seats": 121,
        "base_price": 159.00,
    },
    {
        "flight_number": "LH442",
        "airline": "LH",
        "origin": "LHR",
        "destination": "FRA",
        "departure": datetime(2026, 10, 15, 14, 30),
        "duration_minutes": 95,
        "total_seats": 200,
        "available_seats": 98,
        "base_price": 159.00,
    },
    {
        "flight_number": "LH760",
        "airline": "LH",
        "origin": "FRA",
        "destination": "DEL",
        "departure": datetime(2026, 10, 15, 13, 0),
        "duration_minutes": 470,
        "total_seats": 280,
        "available_seats": 213,
        "base_price": 599.00,
    },
    {
        "flight_number": "EY201",
        "airline": "EY",
        "origin": "AUH",
        "destination": "LHR",
        "departure": datetime(2026, 10, 15, 9, 45),
        "duration_minutes": 440,
        "total_seats": 280,
        "available_seats": 189,
        "base_price": 529.00,
    },
    {
        "flight_number": "EY202",
        "airline": "EY",
        "origin": "LHR",
        "destination": "AUH",
        "departure": datetime(2026, 10, 15, 20, 0),
        "duration_minutes": 415,
        "total_seats": 280,
        "available_seats": 165,
        "base_price": 529.00,
    },
    {
        "flight_number": "AM400",
        "airline": "AM",
        "origin": "JFK",
        "destination": "ORD",
        "departure": datetime(2026, 10, 15, 11, 0),
        "duration_minutes": 165,
        "total_seats": 160,
        "available_seats": 117,
        "base_price": 189.00,
    },
    {
        "flight_number": "BA178",
        "airline": "BA",
        "origin": "LHR",
        "destination": "JFK",
        "departure": datetime(2026, 10, 15, 16, 30),
        "duration_minutes": 450,
        "total_seats": 300,
        "available_seats": 226,
        "base_price": 649.00,
    },
    {
        "flight_number": "BA179",
        "airline": "BA",
        "origin": "JFK",
        "destination": "LHR",
        "departure": datetime(2026, 10, 15, 21, 15),
        "duration_minutes": 425,
        "total_seats": 300,
        "available_seats": 204,
        "base_price": 649.00,
    },
    {
        "flight_number": "A3990",
        "airline": "A3",
        "origin": "ATH",
        "destination": "CDG",
        "departure": datetime(2026, 10, 16, 7, 30),
        "duration_minutes": 195,
        "total_seats": 180,
        "available_seats": 133,
        "base_price": 199.00,
    },
]


# Reusable synthetic schedule templates used for long-range test/demo coverage.
# Each template is repeated for every calendar day in the requested window.
SCHEDULE_TEMPLATES = [
    {
        "flight_number": "A3101",
        "airline": "A3",
        "origin": "ATH",
        "destination": "SKG",
        "hour": 9,
        "minute": 0,
        "duration_minutes": 55,
        "total_seats": 180,
        "base_price": 89.00,
    },
    {
        "flight_number": "A3103",
        "airline": "A3",
        "origin": "ATH",
        "destination": "SKG",
        "hour": 18,
        "minute": 0,
        "duration_minutes": 55,
        "total_seats": 180,
        "base_price": 99.00,
    },
    {
        "flight_number": "A3102",
        "airline": "A3",
        "origin": "SKG",
        "destination": "ATH",
        "hour": 12,
        "minute": 0,
        "duration_minutes": 55,
        "total_seats": 180,
        "base_price": 89.00,
    },
    {
        "flight_number": "A3104",
        "airline": "A3",
        "origin": "SKG",
        "destination": "ATH",
        "hour": 20,
        "minute": 30,
        "duration_minutes": 55,
        "total_seats": 180,
        "base_price": 99.00,
    },
    {
        "flight_number": "A3205",
        "airline": "A3",
        "origin": "ATH",
        "destination": "LHR",
        "hour": 10,
        "minute": 30,
        "duration_minutes": 245,
        "total_seats": 210,
        "base_price": 249.00,
    },
    {
        "flight_number": "A3206",
        "airline": "A3",
        "origin": "ATH",
        "destination": "LHR",
        "hour": 16,
        "minute": 0,
        "duration_minutes": 245,
        "total_seats": 210,
        "base_price": 269.00,
    },
    {
        "flight_number": "LH441",
        "airline": "LH",
        "origin": "FRA",
        "destination": "LHR",
        "hour": 8,
        "minute": 15,
        "duration_minutes": 95,
        "total_seats": 200,
        "base_price": 159.00,
    },
    {
        "flight_number": "LH443",
        "airline": "LH",
        "origin": "FRA",
        "destination": "LHR",
        "hour": 16,
        "minute": 0,
        "duration_minutes": 95,
        "total_seats": 200,
        "base_price": 179.00,
    },
    {
        "flight_number": "LH442",
        "airline": "LH",
        "origin": "LHR",
        "destination": "FRA",
        "hour": 14,
        "minute": 30,
        "duration_minutes": 95,
        "total_seats": 200,
        "base_price": 159.00,
    },
    {
        "flight_number": "LH444",
        "airline": "LH",
        "origin": "LHR",
        "destination": "FRA",
        "hour": 20,
        "minute": 30,
        "duration_minutes": 95,
        "total_seats": 200,
        "base_price": 179.00,
    },
    {
        "flight_number": "LH760",
        "airline": "LH",
        "origin": "FRA",
        "destination": "DEL",
        "hour": 13,
        "minute": 0,
        "duration_minutes": 470,
        "total_seats": 280,
        "base_price": 599.00,
    },
    {
        "flight_number": "LH761",
        "airline": "LH",
        "origin": "DEL",
        "destination": "FRA",
        "hour": 22,
        "minute": 0,
        "duration_minutes": 470,
        "total_seats": 280,
        "base_price": 599.00,
    },
    {
        "flight_number": "EY201",
        "airline": "EY",
        "origin": "AUH",
        "destination": "LHR",
        "hour": 9,
        "minute": 45,
        "duration_minutes": 440,
        "total_seats": 280,
        "base_price": 529.00,
    },
    {
        "flight_number": "EY203",
        "airline": "EY",
        "origin": "AUH",
        "destination": "LHR",
        "hour": 18,
        "minute": 0,
        "duration_minutes": 440,
        "total_seats": 280,
        "base_price": 559.00,
    },
    {
        "flight_number": "EY202",
        "airline": "EY",
        "origin": "LHR",
        "destination": "AUH",
        "hour": 20,
        "minute": 0,
        "duration_minutes": 415,
        "total_seats": 280,
        "base_price": 529.00,
    },
    {
        "flight_number": "BA178",
        "airline": "BA",
        "origin": "LHR",
        "destination": "JFK",
        "hour": 16,
        "minute": 30,
        "duration_minutes": 450,
        "total_seats": 300,
        "base_price": 649.00,
    },
    {
        "flight_number": "BA180",
        "airline": "BA",
        "origin": "LHR",
        "destination": "JFK",
        "hour": 21,
        "minute": 0,
        "duration_minutes": 450,
        "total_seats": 300,
        "base_price": 679.00,
    },
    {
        "flight_number": "BA179",
        "airline": "BA",
        "origin": "JFK",
        "destination": "LHR",
        "hour": 21,
        "minute": 15,
        "duration_minutes": 425,
        "total_seats": 300,
        "base_price": 649.00,
    },
    {
        "flight_number": "AM400",
        "airline": "AM",
        "origin": "JFK",
        "destination": "ORD",
        "hour": 11,
        "minute": 0,
        "duration_minutes": 165,
        "total_seats": 160,
        "base_price": 189.00,
    },
    {
        "flight_number": "AM402",
        "airline": "AM",
        "origin": "JFK",
        "destination": "ORD",
        "hour": 18,
        "minute": 0,
        "duration_minutes": 165,
        "total_seats": 160,
        "base_price": 209.00,
    },
    {
        "flight_number": "AM401",
        "airline": "AM",
        "origin": "ORD",
        "destination": "JFK",
        "hour": 8,
        "minute": 0,
        "duration_minutes": 165,
        "total_seats": 160,
        "base_price": 189.00,
    },
    {
        "flight_number": "A3990",
        "airline": "A3",
        "origin": "ATH",
        "destination": "CDG",
        "hour": 7,
        "minute": 30,
        "duration_minutes": 195,
        "total_seats": 180,
        "base_price": 199.00,
    },
    {
        "flight_number": "A3991",
        "airline": "A3",
        "origin": "CDG",
        "destination": "ATH",
        "hour": 12,
        "minute": 0,
        "duration_minutes": 195,
        "total_seats": 180,
        "base_price": 199.00,
    },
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
