import hmac
import logging
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, EmailStr
from app.core.auth import (
    DEMO_USERS,
    User,
    create_access_token,
    get_current_user,
)
from app.core.errors import unprocessable
from app.core.production_safety import is_production_runtime
from app.schemas.auth import DemoUser
from app.schemas.common import ErrorDetail

# 403, not 503: the action is turned off here; retrying later will not help.
_TURNED_OFF_RESPONSES: dict[int | str, dict[str, Any]] = {
    403: {"model": ErrorDetail, "description": "Turned off on this deployment (not a temporary outage)."}
}

logger = logging.getLogger("qahub.auth")

router = APIRouter(prefix="/auth", tags=["auth"])

# Input cap (roadmap P2-9). Checked in the route, not with Field(max_length), so
# an oversized attempt gets its log line too.
MAX_PASSWORD_CHARS = 128
# Compared against when the email is unknown, so an unknown account costs the
# same constant-time comparison as a known one (no timing signal).
_NO_ACCOUNT_PASSWORD = "\x00no-such-demo-account\x00"


class LoginRequest(BaseModel):
    email: EmailStr
    password: str


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: User


def _log_login(request: Request, result: str) -> None:
    """One line per attempt: the result and the request ID, never the email or the password."""
    logger.log(
        logging.INFO if result == "success" else logging.WARNING,
        "login attempt",
        extra={"result": result, "request_id": getattr(request.state, "request_id", None)},
    )


@router.post(
    "/login",
    response_model=TokenResponse,
    responses={**_TURNED_OFF_RESPONSES, 401: {"model": ErrorDetail, "description": "Wrong email or password."}},
)
async def login(payload: LoginRequest, request: Request):
    """Authenticate with email and password, issuing a JWT access token."""
    if is_production_runtime():
        _log_login(request, "turned_off")
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="Demo authentication is disabled in production"
        )
    if len(payload.password) > MAX_PASSWORD_CHARS:
        _log_login(request, "password_too_long")
        raise unprocessable(f"password must be at most {MAX_PASSWORD_CHARS} characters", loc=("body", "password"))
    email_clean = payload.email.lower()
    user_record = DEMO_USERS.get(email_clean)

    expected = user_record["password"] if user_record else _NO_ACCOUNT_PASSWORD
    password_ok = hmac.compare_digest(expected.encode("utf-8"), payload.password.encode("utf-8"))
    if not user_record or not password_ok:
        _log_login(request, "invalid_credentials")
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password",
            headers={"WWW-Authenticate": "Bearer"},
        )

    user = User(
        id=user_record["id"],
        email=user_record["email"],
        name=user_record["name"],
        role=user_record["role"],
    )

    token = create_access_token(user)
    _log_login(request, "success")
    return TokenResponse(access_token=token, token_type="bearer", user=user)


@router.get("/demo-users", response_model=list[DemoUser])
async def list_demo_users():
    """List non-sensitive synthetic demo personas; credentials are never returned."""
    if is_production_runtime():
        raise HTTPException(status_code=404, detail="Not found")
    return [{"role": user["role"], "name": user["name"], "email": user["email"]} for user in DEMO_USERS.values()]


@router.post("/demo-session", response_model=TokenResponse)
async def create_demo_session():
    """
    Issues a server-controlled, scoped demo passenger identity JWT token
    for friction-free public portfolio exploration without requiring user credentials.
    """
    demo_rec = DEMO_USERS["passenger@qahub.io"]
    user = User(
        id=demo_rec["id"],
        email=demo_rec["email"],
        name=demo_rec["name"],
        role=demo_rec["role"],
    )
    token = create_access_token(user)
    return TokenResponse(access_token=token, token_type="bearer", user=user)


@router.get("/me", response_model=User)
async def get_my_profile(current_user: User = Depends(get_current_user)):
    """Retrieve currently authenticated user profile and assigned role."""
    return current_user
