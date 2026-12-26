"""POST /auth/login password hygiene and log line (roadmap P2-9, P2-10).

Constant-time comparison, a length cap that never echoes the password back,
and unchanged 401 behaviour for wrong or unknown credentials. Synthetic demo
credentials only.
"""

import hmac
import json
import logging

import pytest
from fastapi.testclient import TestClient

from app.core.observability import JsonFormatter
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
    [error] = res.json()["detail"]
    assert set(error) == {"loc", "msg", "type"}
    assert error["loc"] == ["body", "password"]
    assert str(auth_router.MAX_PASSWORD_CHARS) in error["msg"]


# --- one log line per attempt ----------------------------------------------------


@pytest.fixture
def login_lines(caplog, monkeypatch):
    # Alembic's fileConfig in the migration tests disables existing loggers.
    monkeypatch.setattr(logging.getLogger("qahub.auth"), "disabled", False)
    caplog.set_level(logging.INFO, logger="qahub.auth")
    return lambda: [r for r in caplog.records if r.name == "qahub.auth" and r.getMessage() == "login attempt"]


@pytest.mark.parametrize(
    "email, password, status, result, level",
    [
        pytest.param("qa@qahub.io", "qa123", 200, "success", "INFO", id="success"),
        pytest.param("qa@qahub.io", "Wrong-Pass-77", 401, "invalid_credentials", "WARNING", id="wrong-password"),
        pytest.param("nobody@example.com", "Wrong-Pass-77", 401, "invalid_credentials", "WARNING", id="unknown-email"),
        pytest.param("qa@qahub.io", "Wrong-Pass-77" * 20, 422, "password_too_long", "WARNING", id="oversized"),
    ],
)
def test_each_login_attempt_writes_one_line(client: TestClient, login_lines, email, password, status, result, level):
    res = client.post(
        LOGIN, json={"email": email, "password": password}, headers={"X-Request-ID": f"req-login-{result}"}
    )
    assert res.status_code == status
    [line] = login_lines()
    assert (line.levelname, line.result, line.request_id) == (level, result, f"req-login-{result}")
    text = JsonFormatter().format(line)
    assert email not in text and email.split("@")[0] not in json.loads(text).values()
    assert password not in text
    assert set(json.loads(text)) == {"timestamp", "level", "logger", "message", "result", "request_id"}


def test_login_that_is_turned_off_writes_one_line(client: TestClient, login_lines, monkeypatch):
    monkeypatch.setattr(auth_router, "is_production_runtime", lambda: True)
    res = client.post(LOGIN, json={"email": "qa@qahub.io", "password": "qa123"})
    assert res.status_code == 403
    assert [line.result for line in login_lines()] == ["turned_off"]


def test_wrong_and_unknown_accounts_leave_the_same_trace(client: TestClient, login_lines):
    """The log must not become a list of which accounts exist."""
    for email in ("qa@qahub.io", "nobody@example.com"):
        client.post(LOGIN, json={"email": email, "password": "Wrong-Pass-77"})
    first, second = login_lines()
    assert (first.levelname, first.result) == (second.levelname, second.result)


def test_login_documents_its_401(client: TestClient):
    declared = client.get("/openapi.json").json()["paths"][LOGIN]["post"]["responses"]
    schema = {"$ref": "#/components/schemas/ErrorDetail"}
    assert declared["401"]["content"]["application/json"]["schema"] == schema
