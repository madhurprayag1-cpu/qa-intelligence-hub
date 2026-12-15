import base64
import hashlib
import hmac
import json
import os
import secrets
import time
from typing import Any, Dict, List, Optional
from fastapi import Depends, HTTPException, Security, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel
from app.core.config import settings
from app.core.production_safety import is_production_runtime

# Example values from docs/.env.example; never valid in production.
_PLACEHOLDER_JWT_SECRETS = frozenset({"change-me", "replace-with-at-least-32-random-characters"})


def _jwt_secret() -> str:
    configured = os.getenv("JWT_SECRET", settings.jwt_secret)
    # Same fail-closed detection as the edge middleware: a deploy without the
    # expected env markers must not start with a guessable or ephemeral secret.
    if is_production_runtime():
        if len(configured) < 32 or configured in _PLACEHOLDER_JWT_SECRETS:
            raise RuntimeError("JWT_SECRET must contain at least 32 characters in production")
        return configured
    # Local-only ephemeral fallback; configure JWT_SECRET for stable development tokens.
    return configured or secrets.token_urlsafe(48)


JWT_SECRET = _jwt_secret()
JWT_ALGORITHM = "HS256"
TOKEN_EXPIRY_SECONDS = 3600 * 24  # 24 hours

security_bearer = HTTPBearer(auto_error=False)


class User(BaseModel):
    id: int
    email: str
    name: str
    role: str  # passenger, qa_engineer, release_manager, admin


# Synthetic deterministic demo users for portfolio testing
DEMO_USERS: Dict[str, Dict[str, Any]] = {
    "passenger@qahub.io": {
        "id": 101,
        "email": "passenger@qahub.io",
        "name": "Alice Passenger",
        "password": "passenger123",
        "role": "passenger",
    },
    "qa@qahub.io": {
        "id": 201,
        "email": "qa@qahub.io",
        "name": "Bob QE",
        "password": "qa123",
        "role": "qa_engineer",
    },
    "release@qahub.io": {
        "id": 301,
        "email": "release@qahub.io",
        "name": "Carol Release Manager",
        "password": "release123",
        "role": "release_manager",
    },
    "admin@qahub.io": {
        "id": 401,
        "email": "admin@qahub.io",
        "name": "Dave Administrator",
        "password": "admin123",
        "role": "admin",
    },
}


def _b64_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode("utf-8").rstrip("=")


def _b64_decode(data_str: str) -> bytes:
    padding = 4 - (len(data_str) % 4)
    if padding and padding < 4:
        data_str += "=" * padding
    return base64.urlsafe_b64decode(data_str.encode("utf-8"))


def create_access_token(user: User, custom_claims: Optional[Dict[str, Any]] = None) -> str:
    """Generates a standard HS256 signed JSON Web Token."""
    header = {"alg": JWT_ALGORITHM, "typ": "JWT"}
    now = int(time.time())
    payload = {
        "sub": str(user.id),
        "email": user.email,
        "name": user.name,
        "role": user.role,
        "iat": now,
        "exp": now + TOKEN_EXPIRY_SECONDS,
    }
    if custom_claims:
        payload.update(custom_claims)

    header_b64 = _b64_encode(json.dumps(header, separators=(",", ":")).encode("utf-8"))
    payload_b64 = _b64_encode(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    signing_input = f"{header_b64}.{payload_b64}".encode("utf-8")

    signature = hmac.new(JWT_SECRET.encode("utf-8"), signing_input, hashlib.sha256).digest()
    sig_b64 = _b64_encode(signature)

    return f"{header_b64}.{payload_b64}.{sig_b64}"


def decode_access_token(token: str) -> Dict[str, Any]:
    """Validates signature and expiration of an access token."""
    parts = token.split(".")
    if len(parts) != 3:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Malformed authentication token",
            headers={"WWW-Authenticate": "Bearer"},
        )

    header_b64, payload_b64, sig_b64 = parts
    signing_input = f"{header_b64}.{payload_b64}".encode("utf-8")
    expected_sig = hmac.new(JWT_SECRET.encode("utf-8"), signing_input, hashlib.sha256).digest()

    try:
        actual_sig = _b64_decode(sig_b64)
    except Exception:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid token signature encoding",
            headers={"WWW-Authenticate": "Bearer"},
        )

    if not hmac.compare_digest(expected_sig, actual_sig):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid token signature or tampered credentials",
            headers={"WWW-Authenticate": "Bearer"},
        )

    try:
        payload = json.loads(_b64_decode(payload_b64).decode("utf-8"))
    except Exception:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid token payload",
            headers={"WWW-Authenticate": "Bearer"},
        )

    if "exp" not in payload or payload["exp"] < int(time.time()):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication token has expired",
            headers={"WWW-Authenticate": "Bearer"},
        )

    return payload


async def get_current_user_optional(
    credentials: Optional[HTTPAuthorizationCredentials] = Security(security_bearer),
) -> Optional[User]:
    """Extracts authenticated user if token is supplied, otherwise returns None."""
    if not credentials or not credentials.credentials:
        return None

    payload = decode_access_token(credentials.credentials)
    return _user_from_payload(payload)


async def get_current_user(
    credentials: Optional[HTTPAuthorizationCredentials] = Security(security_bearer),
) -> User:
    """Enforces valid authentication token presence."""
    if not credentials or not credentials.credentials:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing Authorization Bearer token",
            headers={"WWW-Authenticate": "Bearer"},
        )

    payload = decode_access_token(credentials.credentials)
    return _user_from_payload(payload)


async def get_current_domain_user(
    credentials: Optional[HTTPAuthorizationCredentials] = Security(security_bearer),
) -> User:
    """
    Resolves the caller of a multi-domain SUT operation (fintech, ecommerce,
    telecom, healthcare). A valid bearer token is required in every runtime
    (roadmap P1-6): a caller without one gets the same 401 as get_current_user.
    Caller-supplied X-User-Role / X-User-Id headers never create or change an
    identity; the demo UI gets a token from POST /auth/demo-session first.
    """
    return await get_current_user(credentials)


def _user_from_payload(payload: Dict[str, Any]) -> User:
    try:
        return User(
            id=int(payload["sub"]),
            email=str(payload["email"]),
            name=str(payload["name"]),
            role=str(payload["role"]),
        )
    except (KeyError, TypeError, ValueError) as err:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid authentication token claims",
            headers={"WWW-Authenticate": "Bearer"},
        ) from err


def require_roles(allowed_roles: List[str]):
    """Role-based access control (RBAC) dependency factory."""

    async def role_checker(current_user: User = Depends(get_current_user)) -> User:
        if current_user.role not in allowed_roles and current_user.role != "admin":
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Forbidden: Insufficient privileges. Required one of: {allowed_roles}, your role: '{current_user.role}'",
            )
        return current_user

    return role_checker
