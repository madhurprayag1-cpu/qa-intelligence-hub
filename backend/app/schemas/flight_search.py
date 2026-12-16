"""Response models for the flight search router."""

from pydantic import BaseModel

from app.core.timeutil import NaiveUtcDateTime


class FlightSearchResult(BaseModel):
    """One flight in GET /search/flights."""

    flight_id: int
    flight_number: str
    airline: str
    origin: str
    destination: str
    departure_time: NaiveUtcDateTime
    arrival_time: NaiveUtcDateTime
    duration_minutes: int
    available_seats: int
    base_price: float
