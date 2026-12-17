import base64
import hashlib
import hmac
import json
import logging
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

# SHA-256 digests of secrets that were once committed and are still public in
# old, unreferenced commits GitHub keeps serving (secrets audit, Dec 2026).
# Stored as digests so the old values are not published again here.
_LEAKED_JWT_SECRET_SHA256 = frozenset({"12b8f5240be1625e46465c224dfde4e988a7c30bb158abed77e26357908ee261"})


def _is_leaked_jwt_secret(value: str) -> bool:
    return hashlib.sha256(value.encode("utf-8")).hexdigest() in _LEAKED_JWT_SECRET_SHA256


def _jwt_secret() -> str:
    configured = os.getenv("JWT_SECRET", settings.jwt_secret)
    # Same fail-closed detection as the edge middleware: a deploy without the
    # expected env markers must not start with a guessable or ephemeral secret.
    if is_production_runtime():
        if len(configured) < 32 or configured in _PLACEHOLDER_JWT_SECRETS or _is_leaked_jwt_secret(configured):
            raise RuntimeError(
                "JWT_SECRET must contain at least 32 characters and must not be a placeholder "
                "or a previously leaked value in production"
            )
        return configured
    # Local-only ephemeral fallback; configure JWT_SECRET for stable development tokens.
    return configured or secrets.token_urlsafe(48)


JWT_SECRET = _jwt_secret()
JWT_ALGORITHM = "HS256"

logger = logging.getLogger("qahub.auth")

# Token lifetime (roadmap P2-10). JWT_EXPIRY_SECONDS overrides it within the
# bounds below; a missing, non-numeric or out-of-range value uses the default.
DEFAULT_TOKEN_EXPIRY_SECONDS = 8 * 3600
MIN_TOKEN_EXPIRY_SECONDS = 60
MAX_TOKEN_EXPIRY_SECONDS = 24 * 3600

# Issuer and audience every new token carries and every token must match.
DEFAULT_JWT_ISSUER = "qa-intelligence-hub"
DEFAULT_JWT_AUDIENCE = "qa-intelligence-hub-api"

# Tokens minted before iss/aud existed had a fixed 24 h life. They stay valid
# until their own exp (JWT_ACCEPT_LEGACY_TOKENS=false turns this off); no new
# token has that shape, so the grace path empties itself within 24 h of deploy.
LEGACY_TOKEN_MAX_LIFETIME_SECONDS = 24 * 3600

# Claims create_access_token owns. custom_claims may add claims, never replace
# these: an override of role/sub/email would mint another identity.
RESERVED_CLAIMS = frozenset({"sub", "email", "name", "role", "iat", "exp", "nbf", "iss", "aud"})

_FALSE_VALUES = frozenset({"0", "false", "no", "off"})


def token_expiry_seconds() -> int:
    raw = os.getenv("JWT_EXPIRY_SECONDS", "").strip()
    if not raw:
        return DEFAULT_TOKEN_EXPIRY_SECONDS
    try:
        value = int(raw)
    except ValueError:
        value = 0
    if MIN_TOKEN_EXPIRY_SECONDS <= value <= MAX_TOKEN_EXPIRY_SECONDS:
        return value
    logger.warning(
        "JWT_EXPIRY_SECONDS must be an integer from %d to %d; using %d",
        MIN_TOKEN_EXPIRY_SECONDS,
        MAX_TOKEN_EXPIRY_SECONDS,
        DEFAULT_TOKEN_EXPIRY_SECONDS,
    )
    return DEFAULT_TOKEN_EXPIRY_SECONDS


def jwt_issuer() -> str:
    return os.getenv("JWT_ISSUER", "").strip() or DEFAULT_JWT_ISSUER


def jwt_audience() -> str:
    return os.getenv("JWT_AUDIENCE", "").strip() or DEFAULT_JWT_AUDIENCE


def _legacy_tokens_accepted() -> bool:
    return os.getenv("JWT_ACCEPT_LEGACY_TOKENS", "").strip().lower() not in _FALSE_VALUES


# Kept for importers of the old constant: the lifetime configured at start-up.
TOKEN_EXPIRY_SECONDS = token_expiry_seconds()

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


def _unauthorized(detail: str) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail=detail,
        headers={"WWW-Authenticate": "Bearer"},
    )


def create_access_token(user: User, custom_claims: Optional[Dict[str, Any]] = None) -> str:
    """Generates a standard HS256 signed JSON Web Token.

    custom_claims may add claims but never replace a RESERVED_CLAIMS entry
    (ValueError), so no caller can change the identity, role or lifetime.
    """
    clashes = sorted(RESERVED_CLAIMS.intersection(custom_claims or {}))
    if clashes:
        raise ValueError(f"custom_claims cannot set reserved claims: {', '.join(clashes)}")
    header = {"alg": JWT_ALGORITHM, "typ": "JWT"}
    now = int(time.time())
    payload = {
        "sub": str(user.id),
        "email": user.email,
        "name": user.name,
        "role": user.role,
        "iat": now,
        "exp": now + token_expiry_seconds(),
        "iss": jwt_issuer(),
        "aud": jwt_audience(),
    }
    if custom_claims:
        payload.update(custom_claims)

    header_b64 = _b64_encode(json.dumps(header, separators=(",", ":")).encode("utf-8"))
    payload_b64 = _b64_encode(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    signing_input = f"{header_b64}.{payload_b64}".encode("utf-8")

    signature = hmac.new(JWT_SECRET.encode("utf-8"), signing_input, hashlib.sha256).digest()
    sig_b64 = _b64_encode(signature)

    return f"{header_b64}.{payload_b64}.{sig_b64}"


def _audience_matches(aud: Any, expected: str) -> bool:
    if isinstance(aud, str):
        return hmac.compare_digest(aud, expected)
    if isinstance(aud, list):
        return any(isinstance(item, str) and hmac.compare_digest(item, expected) for item in aud)
    return False


def _is_legacy_token(payload: Dict[str, Any]) -> bool:
    """A token minted before iss/aud existed: neither claim, a 24 h life at most."""
    if "iss" in payload or "aud" in payload or not _legacy_tokens_accepted():
        return False
    iat, exp = payload.get("iat"), payload.get("exp")
    if not isinstance(iat, int) or isinstance(iat, bool) or not isinstance(exp, (int, float)):
        return False
    return 0 < exp - iat <= LEGACY_TOKEN_MAX_LIFETIME_SECONDS


def _verify_issuer_and_audience(payload: Dict[str, Any]) -> None:
    if _is_legacy_token(payload):
        return
    iss = payload.get("iss")
    if (
        not isinstance(iss, str)
        or not hmac.compare_digest(iss, jwt_issuer())
        or not _audience_matches(payload.get("aud"), jwt_audience())
    ):
        raise _unauthorized("Invalid token issuer or audience")


def decode_access_token(token: str) -> Dict[str, Any]:
    """Validates signature, algorithm, expiry, issuer and audience of an access token."""
    parts = token.split(".")
    if len(parts) != 3:
        raise _unauthorized("Malformed authentication token")

    header_b64, payload_b64, sig_b64 = parts
    signing_input = f"{header_b64}.{payload_b64}".encode("utf-8")
    expected_sig = hmac.new(JWT_SECRET.encode("utf-8"), signing_input, hashlib.sha256).digest()

    try:
        actual_sig = _b64_decode(sig_b64)
    except Exception as exc:
        raise _unauthorized("Invalid token signature encoding") from exc

    if not hmac.compare_digest(expected_sig, actual_sig):
        raise _unauthorized("Invalid token signature or tampered credentials")

    try:
        header = json.loads(_b64_decode(header_b64).decode("utf-8"))
    except Exception:
        logger.warning("Rejecting access token: header is not base64url-encoded JSON", exc_info=True)
        header = None
    if not isinstance(header, dict) or header.get("alg") != JWT_ALGORITHM:
        raise _unauthorized("Unsupported token algorithm")

    try:
        payload = json.loads(_b64_decode(payload_b64).decode("utf-8"))
    except Exception as exc:
        raise _unauthorized("Invalid token payload") from exc
    if not isinstance(payload, dict):
        raise _unauthorized("Invalid token payload")

    exp = payload.get("exp")
    if not isinstance(exp, (int, float)) or isinstance(exp, bool) or exp < int(time.time()):
        raise _unauthorized("Authentication token has expired")

    _verify_issuer_and_audience(payload)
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
