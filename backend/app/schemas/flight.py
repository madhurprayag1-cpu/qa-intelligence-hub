"""Response models for the flights router (roadmap P2-11).

GET /flights nests the airline and both airports; GET /flights/search keeps the
flat search shape (``app.schemas.flight_search.FlightSearchResult``). Field
order matches the JSON the route sent before it was typed.
"""

from pydantic import BaseModel

from app.core.timeutil import NaiveUtcDateTime


class FlightAirlineRef(BaseModel):
    """The airline of one flight in GET /flights."""

    code: str
    name: str


class FlightAirportRef(BaseModel):
    """The origin or destination airport of one flight in GET /flights."""

    code: str
    name: str
    city: str


class FlightListItem(BaseModel):
    """One active flight in GET /flights."""

    id: int
    flight_number: str
    airline: FlightAirlineRef
    origin: FlightAirportRef
    destination: FlightAirportRef
    departure_time: NaiveUtcDateTime
    arrival_time: NaiveUtcDateTime
    duration_minutes: int
    total_seats: int
    available_seats: int
    base_price: float
    active: bool
