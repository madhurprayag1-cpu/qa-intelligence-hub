"""Response models for the auth router (app/routers/auth.py)."""

from pydantic import BaseModel


class DemoUser(BaseModel):
    """A synthetic demo persona in GET /auth/demo-users. Credentials are never included."""

    role: str
    name: str
    email: str
