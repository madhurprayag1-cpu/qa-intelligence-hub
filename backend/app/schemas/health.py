"""Response models for the health router (liveness; readiness lives in the router)."""

from pydantic import BaseModel, Field


class LivenessResponse(BaseModel):
    """GET /health: the process is up. No dependency is checked."""

    status: str
    service: str
    version: str
    environment: str
    public_demo_read_only: bool = Field(
        description="True on the public demo, where state-changing requests are blocked."
    )
    revision: str = Field(description='Deployed git commit SHA, or "unknown".')
