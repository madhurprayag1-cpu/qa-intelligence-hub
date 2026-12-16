"""Response models for the airlines router."""

from pydantic import BaseModel


class AirlineSummary(BaseModel):
    """One airline in GET /airlines."""

    id: int
    code: str
    name: str
    country: str
    active: bool
