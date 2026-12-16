"""JWT hygiene (roadmap P2-10): reserved claims, iss/aud, expiry, legacy grace.

All secrets and identities are synthetic. Tokens are built with the app's own
signing key so each test exercises exactly one decode rule.
"""

import base64
import hashlib
import hmac
import json
import time

import pytest
from fastapi import HTTPException

from app.core import auth
from app.core.auth import User

FROZEN_NOW = 1_800_000_000
HS256_HEADER = {"alg": "HS256", "typ": "JWT"}


def _user(role: str = "passenger") -> User:
    return User(id=101, email="passenger@qahub.io", name="Alice Passenger", role=role)


def _b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _payload_of(token: str) -> dict:
    segment = token.split(".")[1]
    return json.loads(base64.urlsafe_b64decode(segment + "=" * (-len(segment) % 4)))


def _sign(payload: dict, header: dict | None = None) -> str:
    header_segment = _b64url(json.dumps(header or HS256_HEADER, separators=(",", ":")).encode())
    payload_segment = _b64url(json.dumps(payload, separators=(",", ":")).encode())
    signing_input = f"{header_segment}.{payload_segment}".encode()
    signature = hmac.new(auth.JWT_SECRET.encode(), signing_input, hashlib.sha256).digest()
    return f"{header_segment}.{payload_segment}.{_b64url(signature)}"


def _claims(**overrides) -> dict:
    claims = {
        "sub": "101",
        "email": "passenger@qahub.io",
        "name": "Alice Passenger",
        "role": "passenger",
        "iat": FROZEN_NOW,
        "exp": FROZEN_NOW + 3600,
        "iss": auth.jwt_issuer(),
        "aud": auth.jwt_audience(),
    }
    claims.update(overrides)
    return {key: value for key, value in claims.items() if value is not None}


def _legacy_claims(**overrides) -> dict:
    """The shape every token had before this change: no iss, no aud, 24 h life."""
    return _claims(**{"iss": None, "aud": None, "exp": FROZEN_NOW + 86_400, **overrides})


def _rejected(token: str) -> HTTPException:
    with pytest.raises(HTTPException) as exc_info:
        auth.decode_access_token(token)
    assert exc_info.value.status_code == 401
    assert exc_info.value.headers == {"WWW-Authenticate": "Bearer"}
    return exc_info.value


@pytest.fixture
def frozen_time(monkeypatch):
    monkeypatch.setattr(time, "time", lambda: float(FROZEN_NOW))
    return FROZEN_NOW


@pytest.fixture(autouse=True)
def default_jwt_env(monkeypatch):
    for name in ("JWT_ISSUER", "JWT_AUDIENCE", "JWT_EXPIRY_SECONDS", "JWT_ACCEPT_LEGACY_TOKENS"):
        monkeypatch.delenv(name, raising=False)


# --- reserved claims -----------------------------------------------------------


@pytest.mark.parametrize("claim", ["sub", "role", "exp", "iat", "iss", "aud", "email", "name", "nbf"])
def test_custom_claims_cannot_override_reserved_claims(claim):
    with pytest.raises(ValueError, match="reserved"):
        auth.create_access_token(_user(), custom_claims={claim: "attacker-value"})


def test_custom_claims_role_escalation_never_reaches_a_token():
    """The audit finding: custom_claims={'role': 'admin'} used to mint an admin token."""
    with pytest.raises(ValueError):
        auth.create_access_token(_user("passenger"), custom_claims={"role": "admin"})


def test_non_reserved_custom_claims_are_still_added(frozen_time):
    payload = auth.decode_access_token(auth.create_access_token(_user(), custom_claims={"tenant": "demo"}))
    assert payload["tenant"] == "demo"
    assert payload["role"] == "passenger"
    assert payload["exp"] == frozen_time + auth.DEFAULT_TOKEN_EXPIRY_SECONDS


# --- issuer and audience -------------------------------------------------------


def test_new_tokens_carry_issuer_and_audience(frozen_time):
    payload = _payload_of(auth.create_access_token(_user()))
    assert payload["iss"] == "qa-intelligence-hub"
    assert payload["aud"] == "qa-intelligence-hub-api"


def test_issuer_and_audience_are_configurable(monkeypatch, frozen_time):
    monkeypatch.setenv("JWT_ISSUER", "https://issuer.example.test")
    monkeypatch.setenv("JWT_AUDIENCE", "example-api")
    token = auth.create_access_token(_user())
    payload = auth.decode_access_token(token)
    assert (payload["iss"], payload["aud"]) == ("https://issuer.example.test", "example-api")


def test_valid_token_with_issuer_and_audience_is_accepted(frozen_time):
    assert auth.decode_access_token(_sign(_claims()))["sub"] == "101"


def test_audience_list_containing_this_api_is_accepted(frozen_time):
    token = _sign(_claims(aud=["another-api", auth.jwt_audience()]))
    assert auth.decode_access_token(token)["sub"] == "101"


@pytest.mark.parametrize(
    "overrides",
    [
        {"iss": "https://evil.example.test"},
        {"aud": "another-api"},
        {"aud": ["another-api"]},
        {"iss": None},  # aud alone is not the legacy shape
        {"aud": None},  # iss alone is not the legacy shape
    ],
)
def test_wrong_or_partial_issuer_audience_is_rejected(frozen_time, overrides):
    err = _rejected(_sign(_claims(**overrides)))
    assert err.detail == "Invalid token issuer or audience"


def test_token_from_another_deployment_issuer_is_rejected(monkeypatch, frozen_time):
    token = auth.create_access_token(_user())
    monkeypatch.setenv("JWT_ISSUER", "https://other-deployment.example.test")
    assert _rejected(token).detail == "Invalid token issuer or audience"


# --- legacy grace path ---------------------------------------------------------


def test_unexpired_legacy_token_without_iss_aud_still_works(frozen_time):
    """Tokens issued before iss/aud existed keep working until they expire."""
    payload = auth.decode_access_token(_sign(_legacy_claims()))
    assert payload["role"] == "passenger"


def test_expired_legacy_token_is_rejected(frozen_time):
    token = _sign(_legacy_claims(iat=FROZEN_NOW - 86_401, exp=FROZEN_NOW - 1))
    assert _rejected(token).detail == "Authentication token has expired"


def test_legacy_token_longer_than_the_old_24h_life_is_rejected(frozen_time):
    token = _sign(_legacy_claims(exp=FROZEN_NOW + 86_401))
    assert _rejected(token).detail == "Invalid token issuer or audience"


def test_legacy_token_without_iat_is_rejected(frozen_time):
    token = _sign(_legacy_claims(iat=None))
    assert _rejected(token).detail == "Invalid token issuer or audience"


def test_legacy_token_with_zero_lifetime_is_rejected(frozen_time):
    token = _sign(_legacy_claims(iat=FROZEN_NOW, exp=FROZEN_NOW))
    assert _rejected(token).detail == "Invalid token issuer or audience"


def test_legacy_token_with_a_one_second_lifetime_still_works(frozen_time):
    payload = auth.decode_access_token(_sign(_legacy_claims(iat=FROZEN_NOW, exp=FROZEN_NOW + 1)))
    assert payload["sub"] == "101"


def test_legacy_token_with_boolean_iat_is_rejected(monkeypatch):
    # A small clock keeps exp - True inside the legacy 24 h window, so only the
    # bool check stands between this token and the legacy grace path.
    monkeypatch.setattr(time, "time", lambda: 100.0)
    token = _sign(_legacy_claims(iat=True, exp=200))
    assert _rejected(token).detail == "Invalid token issuer or audience"


def test_payload_that_is_not_a_json_object_is_rejected(frozen_time):
    header_segment = _b64url(json.dumps(HS256_HEADER, separators=(",", ":")).encode())
    payload_segment = _b64url(b"[1, 2, 3]")
    signing_input = f"{header_segment}.{payload_segment}".encode()
    signature = _b64url(hmac.new(auth.JWT_SECRET.encode(), signing_input, hashlib.sha256).digest())
    assert _rejected(f"{header_segment}.{payload_segment}.{signature}").detail == "Invalid token payload"


def test_legacy_grace_can_be_switched_off(monkeypatch, frozen_time):
    monkeypatch.setenv("JWT_ACCEPT_LEGACY_TOKENS", "false")
    assert _rejected(_sign(_legacy_claims())).detail == "Invalid token issuer or audience"


# --- header --------------------------------------------------------------------


@pytest.mark.parametrize("header", [{"alg": "none", "typ": "JWT"}, {"alg": "HS512", "typ": "JWT"}, {"typ": "JWT"}])
def test_header_must_declare_hs256(frozen_time, header):
    assert _rejected(_sign(_claims(), header=header)).detail == "Unsupported token algorithm"


def test_undecodable_header_is_rejected(frozen_time):
    good = _sign(_claims())
    _, payload_segment, _ = good.split(".")
    header_segment = _b64url(b"not-json")
    signing_input = f"{header_segment}.{payload_segment}".encode()
    signature = _b64url(hmac.new(auth.JWT_SECRET.encode(), signing_input, hashlib.sha256).digest())
    assert _rejected(f"{header_segment}.{payload_segment}.{signature}").detail == "Unsupported token algorithm"


# --- expiry --------------------------------------------------------------------


def test_default_expiry_is_eight_hours(frozen_time):
    assert auth.DEFAULT_TOKEN_EXPIRY_SECONDS == 8 * 3600
    payload = _payload_of(auth.create_access_token(_user()))
    assert payload["exp"] - payload["iat"] == 8 * 3600


def test_expiry_is_configurable(monkeypatch, frozen_time):
    monkeypatch.setenv("JWT_EXPIRY_SECONDS", "3600")
    payload = _payload_of(auth.create_access_token(_user()))
    assert payload["exp"] == frozen_time + 3600


@pytest.mark.parametrize("value", ["", "abc", "0", "59", "86401", "-5"])
def test_invalid_or_out_of_range_expiry_falls_back_to_default(monkeypatch, frozen_time, value):
    monkeypatch.setenv("JWT_EXPIRY_SECONDS", value)
    assert auth.token_expiry_seconds() == auth.DEFAULT_TOKEN_EXPIRY_SECONDS


@pytest.mark.parametrize("value", ["60", "86400"])
def test_expiry_bounds_are_inclusive(monkeypatch, value):
    monkeypatch.setenv("JWT_EXPIRY_SECONDS", value)
    assert auth.token_expiry_seconds() == int(value)
