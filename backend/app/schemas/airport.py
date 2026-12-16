"""Response models for the airports router."""

from pydantic import BaseModel


class AirportSummary(BaseModel):
    """One airport in GET /airports."""

    id: int
    code: str
    name: str
    city: str
    country: str
    timezone: str
    active: bool
