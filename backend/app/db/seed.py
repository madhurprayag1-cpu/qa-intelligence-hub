from sqlalchemy import select

from app.db.database import SessionLocal
from app.models.airline import Airline


_AIRLINE_FIELDS = ("code", "name", "country", "active")
AIRLINES = [
    dict(zip(_AIRLINE_FIELDS, row))
    for row in (
        ("A3", "Aegean Airlines", "Greece", True),
        ("LH", "Lufthansa", "Germany", True),
        ("AM", "Aeromexico", "Mexico", True),
        ("EY", "Etihad Airways", "United Arab Emirates", True),
        ("BA", "British Airways", "United Kingdom", True),
    )
]


def seed_airlines(session_factory=None) -> None:
    """Insert missing seed rows only; existing rows are never updated or deleted."""
    db = (session_factory or SessionLocal)()

    try:
        for data in AIRLINES:
            existing = db.execute(select(Airline).where(Airline.code == data["code"])).scalar_one_or_none()

            if existing is None:
                db.add(Airline(**data))

        db.commit()
        print("Airline seed completed successfully.")

    finally:
        db.close()


if __name__ == "__main__":
    seed_airlines()
