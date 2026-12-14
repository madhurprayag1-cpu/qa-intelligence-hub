"""Response models for the flight search router."""
from datetime import datetime

from pydantic import BaseModel


class FlightSearchResult(BaseModel):
    """One flight in GET /search/flights."""

    flight_id: int
    flight_number: str
    airline: str
    origin: str
    destination: str
    departure_time: datetime
    arrival_time: datetime
    duration_minutes: int
    available_seats: int
    base_price: float
