"""Focused behaviour tests for app.core.auth that close mutation-testing gaps.

They cover token encoding/signing, every decode rejection path, the expiry
boundary, the local synthetic identity fallback and the RBAC dependency.
All secrets and identities are synthetic.
"""
import asyncio
import base64
import hashlib
import hmac
import json
import time

import pytest
from fastapi import HTTPException
from fastapi.security import HTTPAuthorizationCredentials

from app.core import auth
from app.core.auth import User

FROZEN_NOW = 1_800_000_000
BEARER_CHALLENGE = {"WWW-Authenticate": "Bearer"}
# Base64url of the compact JSON header {"alg":"HS256","typ":"JWT"} (RFC 7519 example form).
COMPACT_HS256_HEADER_B64 = "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9"


def _user(role: str = "qa_engineer") -> User:
    return User(id=201, email="qa@qahub.io", name="Bob QE", role=role)


def _b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _b64url_decode(segment: str) -> bytes:
    return base64.urlsafe_b64decode(segment + "=" * (-len(segment) % 4))


def _signed_token(payload_segment: str, header_segment: str = COMPACT_HS256_HEADER_B64) -> str:
    """Builds a correctly signed token around an arbitrary payload segment."""
    signing_input = f"{header_segment}.{payload_segment}".encode("utf-8")
    signature = hmac.new(auth.JWT_SECRET.encode("utf-8"), signing_input, hashlib.sha256).digest()
    return f"{header_segment}.{payload_segment}.{_b64url(signature)}"


def _creds(token: str) -> HTTPAuthorizationCredentials:
    return HTTPAuthorizationCredentials(scheme="Bearer", credentials=token)


def _assert_401(exc_info, detail: str) -> None:
    assert exc_info.value.status_code == 401
    assert exc_info.value.detail == detail
    assert exc_info.value.headers == BEARER_CHALLENGE


@pytest.fixture
def frozen_time(monkeypatch):
    monkeypatch.setattr(time, "time", lambda: float(FROZEN_NOW))
    return FROZEN_NOW


@pytest.fixture
def local_runtime(monkeypatch):
    monkeypatch.setattr(auth.settings, "environment", "test")
    monkeypatch.delenv("VERCEL_ENV", raising=False)


# --- secret resolution -------------------------------------------------------

def test_configured_secret_is_used_verbatim_outside_production(monkeypatch, local_runtime):
    monkeypatch.setenv("JWT_SECRET", "fake-local-test-secret")
    assert auth._jwt_secret() == "fake-local-test-secret"


def test_missing_secret_falls_back_to_48_byte_random_secret(monkeypatch, local_runtime):
    monkeypatch.setenv("JWT_SECRET", "")
    first, second = auth._jwt_secret(), auth._jwt_secret()
    # token_urlsafe(48) -> 64 url-safe characters (384 bits of entropy).
    assert len(first) == 64
    assert len(second) == 64
    assert first != second


# --- token creation ----------------------------------------------------------

def test_token_header_is_compact_hs256_jwt_header():
    token = auth.create_access_token(_user())
    header_segment = token.split(".")[0]
    assert header_segment == COMPACT_HS256_HEADER_B64
    assert json.loads(_b64url_decode(header_segment)) == {"alg": "HS256", "typ": "JWT"}


def test_token_segments_are_unpadded_base64url():
    token = auth.create_access_token(_user())
    assert token.count(".") == 2
    assert "=" not in token
    # HMAC-SHA256 signature is always 32 bytes -> 43 unpadded characters.
    assert len(token.split(".")[2]) == 43


def test_token_payload_is_compact_json_with_24h_expiry(frozen_time):
    token = auth.create_access_token(_user())
    raw_payload = _b64url_decode(token.split(".")[1])
    expected = {
        "sub": "201",
        "email": "qa@qahub.io",
        "name": "Bob QE",
        "role": "qa_engineer",
        "iat": frozen_time,
        "exp": frozen_time + 86400,
    }
    assert raw_payload == json.dumps(expected, separators=(",", ":")).encode("utf-8")


def test_token_signature_is_hmac_sha256_over_header_and_payload():
    token = auth.create_access_token(_user())
    header_segment, payload_segment, _ = token.split(".")
    assert token == _signed_token(payload_segment, header_segment)


def test_custom_claims_are_added_and_can_override_defaults(frozen_time):
    token = auth.create_access_token(_user(), custom_claims={"tenant": "demo", "exp": frozen_time + 60})
    payload = auth.decode_access_token(token)
    assert payload["tenant"] == "demo"
    assert payload["exp"] == frozen_time + 60
    assert payload["role"] == "qa_engineer"


# --- token decoding: rejection paths -----------------------------------------

@pytest.mark.parametrize("token", ["only-one-part", "two.parts", "a.b.c.d"])
def test_decode_rejects_wrong_segment_count(token):
    with pytest.raises(HTTPException) as exc_info:
        auth.decode_access_token(token)
    _assert_401(exc_info, "Malformed authentication token")


def test_decode_rejects_undecodable_signature_segment():
    valid = auth.create_access_token(_user())
    header_segment, payload_segment, _ = valid.split(".")
    with pytest.raises(HTTPException) as exc_info:
        auth.decode_access_token(f"{header_segment}.{payload_segment}.A")
    _assert_401(exc_info, "Invalid token signature encoding")


def test_decode_rejects_tampered_payload():
    valid = auth.create_access_token(_user(role="passenger"))
    header_segment, _, signature = valid.split(".")
    forged_payload = _b64url(json.dumps({"sub": "101", "role": "admin"}).encode("utf-8"))
    with pytest.raises(HTTPException) as exc_info:
        auth.decode_access_token(f"{header_segment}.{forged_payload}.{signature}")
    _assert_401(exc_info, "Invalid token signature or tampered credentials")


def test_decode_rejects_signed_but_non_json_payload():
    token = _signed_token(_b64url(b"not-json"))
    with pytest.raises(HTTPException) as exc_info:
        auth.decode_access_token(token)
    _assert_401(exc_info, "Invalid token payload")


def test_decode_rejects_signed_token_without_exp_claim():
    payload = {"sub": "201", "email": "qa@qahub.io", "name": "Bob QE", "role": "qa_engineer"}
    token = _signed_token(_b64url(json.dumps(payload).encode("utf-8")))
    with pytest.raises(HTTPException) as exc_info:
        auth.decode_access_token(token)
    _assert_401(exc_info, "Authentication token has expired")


def test_token_is_valid_exactly_at_exp_and_rejected_one_second_later(frozen_time):
    at_boundary = auth.create_access_token(_user(), custom_claims={"exp": frozen_time})
    assert auth.decode_access_token(at_boundary)["exp"] == frozen_time

    expired = auth.create_access_token(_user(), custom_claims={"exp": frozen_time - 1})
    with pytest.raises(HTTPException) as exc_info:
        auth.decode_access_token(expired)
    _assert_401(exc_info, "Authentication token has expired")


# --- claims -> User ----------------------------------------------------------

def test_user_from_payload_maps_every_claim():
    user = auth._user_from_payload({"sub": "301", "email": "release@qahub.io", "name": "Carol", "role": "release_manager"})
    assert user == User(id=301, email="release@qahub.io", name="Carol", role="release_manager")


@pytest.mark.parametrize(
    "payload",
    [
        {"email": "qa@qahub.io", "name": "Bob QE", "role": "qa_engineer"},
        {"sub": "not-a-number", "email": "qa@qahub.io", "name": "Bob QE", "role": "qa_engineer"},
    ],
)
def test_user_from_payload_rejects_missing_or_invalid_claims(payload):
    with pytest.raises(HTTPException) as exc_info:
        auth._user_from_payload(payload)
    _assert_401(exc_info, "Invalid authentication token claims")


# --- request dependencies ----------------------------------------------------

def test_optional_user_is_none_without_credentials():
    assert asyncio.run(auth.get_current_user_optional(None)) is None
    assert asyncio.run(auth.get_current_user_optional(_creds(""))) is None


def test_optional_user_resolves_valid_token():
    token = auth.create_access_token(_user())
    assert asyncio.run(auth.get_current_user_optional(_creds(token))) == _user()


def test_optional_user_still_rejects_invalid_token():
    with pytest.raises(HTTPException) as exc_info:
        asyncio.run(auth.get_current_user_optional(_creds("bad")))
    _assert_401(exc_info, "Malformed authentication token")


def test_required_user_without_token_returns_bearer_challenge():
    with pytest.raises(HTTPException) as exc_info:
        asyncio.run(auth.get_current_user(None))
    _assert_401(exc_info, "Missing Authorization Bearer token")


def _domain_user(credentials=None, role=None, user_id=None) -> User:
    return asyncio.run(auth.get_current_domain_user(credentials, role, user_id))


def test_domain_user_in_production_requires_bearer_token(monkeypatch):
    monkeypatch.setattr(auth.settings, "environment", "production")
    with pytest.raises(HTTPException) as exc_info:
        _domain_user(role="admin", user_id="401")
    _assert_401(exc_info, "Missing Authorization Bearer token")


def test_domain_user_prefers_bearer_token_over_headers(local_runtime):
    token = auth.create_access_token(_user())
    assert _domain_user(_creds(token), role="admin", user_id="999") == _user()


def test_domain_user_defaults_to_synthetic_passenger(local_runtime):
    assert _domain_user() == User(id=101, email="passenger@qahub.io", name="Alice Passenger", role="passenger")


@pytest.mark.parametrize("role", ["unauthorized", "guest", "foreign_user"])
def test_domain_user_unprivileged_roles_get_isolated_identity(local_runtime, role):
    user = _domain_user(role=role, user_id="101")
    assert user == User(id=9999, email=f"{role}@qahub.io", name=f"Demo {role.capitalize()}", role=role)


@pytest.mark.parametrize(
    ("user_id_header", "expected_id"),
    [("202", 202), ("abc", 101), ("", 101), (None, 101)],
)
def test_domain_user_id_header_only_accepts_digits(local_runtime, user_id_header, expected_id):
    user = _domain_user(role="qa_engineer", user_id=user_id_header)
    assert user.id == expected_id
    assert user.role == "qa_engineer"
    assert user.email == "passenger@qahub.io"
    assert user.name == "Alice Passenger"


@pytest.mark.parametrize(
    ("role_header", "expected_role"),
    [
        ("qa_engineer", "qa_engineer"),
        ("account_owner", "passenger"),
        ("practitioner_assigned", "practitioner"),
        ("", "passenger"),
    ],
)
def test_domain_user_role_header_mapping(local_runtime, role_header, expected_role):
    assert _domain_user(role=role_header).role == expected_role


# --- RBAC --------------------------------------------------------------------

def test_require_roles_allows_listed_role():
    checker = auth.require_roles(["qa_engineer", "release_manager"])
    user = _user("qa_engineer")
    assert asyncio.run(checker(user)) is user


def test_require_roles_always_allows_admin():
    checker = auth.require_roles(["qa_engineer"])
    admin = _user("admin")
    assert asyncio.run(checker(admin)) is admin


def test_require_roles_forbids_unlisted_role():
    checker = auth.require_roles(["qa_engineer"])
    with pytest.raises(HTTPException) as exc_info:
        asyncio.run(checker(_user("passenger")))
    assert exc_info.value.status_code == 403
    assert exc_info.value.detail == (
        "Forbidden: Insufficient privileges. Required one of: ['qa_engineer'], your role: 'passenger'"
    )
