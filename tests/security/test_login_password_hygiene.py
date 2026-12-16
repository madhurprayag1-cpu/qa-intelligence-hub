"""POST /auth/login password hygiene (roadmap P2-9, P2-10).

Constant-time comparison, a length cap that never echoes the password back,
and unchanged 401 behaviour for wrong or unknown credentials. Synthetic demo
credentials only.
"""

import hmac

import pytest
from fastapi.testclient import TestClient

from app.routers import auth as auth_router

LOGIN = "/auth/login"


def test_login_compares_passwords_in_constant_time(client: TestClient, monkeypatch):
    calls = []
    real_compare = hmac.compare_digest

    def spy(a, b):
        calls.append((type(a), type(b)))
        return real_compare(a, b)

    monkeypatch.setattr(auth_router.hmac, "compare_digest", spy)
    res = client.post(LOGIN, json={"email": "qa@qahub.io", "password": "qa123"})
    assert res.status_code == 200
    assert calls == [(bytes, bytes)]


def test_unknown_email_still_runs_one_constant_time_compare(client: TestClient, monkeypatch):
    """No early return for an unknown account, so timing does not reveal which emails exist."""
    calls = []
    real_compare = hmac.compare_digest
    monkeypatch.setattr(auth_router.hmac, "compare_digest", lambda a, b: calls.append(1) or real_compare(a, b))
    res = client.post(LOGIN, json={"email": "nobody@qahub.io", "password": "qa123"})
    assert res.status_code == 401
    assert calls == [1]


@pytest.mark.parametrize(
    "body",
    [
        {"email": "qa@qahub.io", "password": "wrong"},
        {"email": "qa@qahub.io", "password": ""},
        {"email": "qa@qahub.io", "password": "qa123 "},
        {"email": "nobody@qahub.io", "password": "qa123"},
    ],
)
def test_wrong_credentials_still_get_401(client: TestClient, body):
    res = client.post(LOGIN, json=body)
    assert res.status_code == 401
    assert res.json()["detail"] == "Invalid email or password"


def test_password_at_the_cap_is_checked_normally(client: TestClient):
    res = client.post(LOGIN, json={"email": "qa@qahub.io", "password": "x" * auth_router.MAX_PASSWORD_CHARS})
    assert res.status_code == 401


def test_oversized_password_gets_422_without_echoing_it(client: TestClient):
    secret_like = "Z" * (auth_router.MAX_PASSWORD_CHARS + 1)
    res = client.post(LOGIN, json={"email": "qa@qahub.io", "password": secret_like})
    assert res.status_code == 422
    assert secret_like not in res.text
    assert str(auth_router.MAX_PASSWORD_CHARS) in res.json()["detail"]
