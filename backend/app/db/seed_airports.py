from sqlalchemy import select

from app.db.database import SessionLocal
from app.models.airport import Airport


_AIRPORT_FIELDS = ("code", "name", "city", "country", "timezone", "active")
AIRPORTS = [
    dict(zip(_AIRPORT_FIELDS, row))
    for row in (
        ("ATH", "Athens International Airport", "Athens", "Greece", "Europe/Athens", True),
        ("SKG", "Thessaloniki Airport", "Thessaloniki", "Greece", "Europe/Athens", True),
        ("LHR", "Heathrow Airport", "London", "United Kingdom", "Europe/London", True),
        ("FRA", "Frankfurt Airport", "Frankfurt", "Germany", "Europe/Berlin", True),
        ("CDG", "Charles de Gaulle Airport", "Paris", "France", "Europe/Paris", True),
        ("AMS", "Amsterdam Airport Schiphol", "Amsterdam", "Netherlands", "Europe/Amsterdam", True),
        ("AUH", "Zayed International Airport", "Abu Dhabi", "United Arab Emirates", "Asia/Dubai", True),
        ("DXB", "Dubai International Airport", "Dubai", "United Arab Emirates", "Asia/Dubai", True),
        ("JFK", "John F. Kennedy International Airport", "New York", "United States", "America/New_York", True),
        ("ORD", "Chicago O'Hare International Airport", "Chicago", "United States", "America/Chicago", True),
        ("BOM", "Chhatrapati Shivaji Maharaj International Airport", "Mumbai", "India", "Asia/Kolkata", True),
        ("DEL", "Indira Gandhi International Airport", "Delhi", "India", "Asia/Kolkata", True),
    )
]


def seed_airports(session_factory=None) -> None:
    """Insert missing seed rows only; existing rows are never updated or deleted."""
    db = (session_factory or SessionLocal)()

    try:
        for data in AIRPORTS:
            existing = db.execute(select(Airport).where(Airport.code == data["code"])).scalar_one_or_none()

            if existing is None:
                db.add(Airport(**data))

        db.commit()
        print("Airport seed completed successfully.")

    finally:
        db.close()


if __name__ == "__main__":
    seed_airports()
