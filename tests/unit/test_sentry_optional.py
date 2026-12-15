"""Optional Sentry error tracking in backend/app/main.py (gap item M7).

Sentry stays off unless SENTRY_DSN is set; when it is on, it starts with
privacy-safe options and its before_send hook strips request bodies, cookies,
auth headers and query strings before anything leaves the process.
"""

import importlib
from unittest import mock

import pytest

app_main = importlib.import_module("app.main")

FAKE_DSN = "https://publickey@o0.ingest.sentry.example/1"


@pytest.mark.parametrize("dsn", [None, "", "   "], ids=["unset", "empty", "blank"])
def test_no_dsn_does_not_initialise_sentry(dsn):
    env = {} if dsn is None else {"SENTRY_DSN": dsn}
    with mock.patch("sentry_sdk.init") as init:
        assert app_main.init_sentry(env) is False
    init.assert_not_called()


def test_dsn_initialises_sentry_with_safe_options():
    env = {"SENTRY_DSN": FAKE_DSN, "VERCEL_ENV": "production", "VERCEL_GIT_COMMIT_SHA": "abc123"}
    with mock.patch("sentry_sdk.init") as init:
        assert app_main.init_sentry(env) is True
    init.assert_called_once()
    kwargs = init.call_args.kwargs
    assert kwargs["dsn"] == FAKE_DSN
    assert kwargs["send_default_pii"] is False
    assert kwargs["max_request_body_size"] == "never"
    assert kwargs["include_local_variables"] is False
    assert kwargs["traces_sample_rate"] == 0.0
    assert kwargs["environment"] == "production"
    assert kwargs["release"] == "abc123"
    assert kwargs["before_send"] is app_main._sentry_before_send


def test_environment_falls_back_to_environment_then_development():
    with mock.patch("sentry_sdk.init") as init:
        app_main.init_sentry({"SENTRY_DSN": FAKE_DSN, "ENVIRONMENT": "staging"})
        app_main.init_sentry({"SENTRY_DSN": FAKE_DSN})
    assert [c.kwargs["environment"] for c in init.call_args_list] == ["staging", "development"]
    assert init.call_args.kwargs["release"] is None


@pytest.mark.parametrize(
    ("raw", "expected"),
    [(None, 0.0), ("", 0.0), ("0.05", 0.05), ("1", 1.0), ("7", 1.0), ("-1", 0.0), ("abc", 0.0), ("nan", 0.0)],
)
def test_traces_sample_rate_from_env_is_clamped(raw, expected):
    env = {"SENTRY_DSN": FAKE_DSN}
    if raw is not None:
        env["SENTRY_TRACES_SAMPLE_RATE"] = raw
    with mock.patch("sentry_sdk.init") as init:
        app_main.init_sentry(env)
    assert init.call_args.kwargs["traces_sample_rate"] == expected


def test_pinned_sdk_accepts_every_option_we_pass():
    """The pinned sentry-sdk takes each option by name (no TypeError at boot).

    Checked against the SDK's signature instead of a real init, so the test
    does not patch FastAPI/Starlette globally for the rest of the suite.
    """
    import inspect

    from sentry_sdk.consts import ClientConstructor

    with mock.patch("sentry_sdk.init") as init:
        app_main.init_sentry({"SENTRY_DSN": FAKE_DSN})
    accepted = inspect.signature(ClientConstructor.__init__).parameters
    assert set(init.call_args.kwargs) <= set(accepted)


def test_before_send_strips_bodies_cookies_auth_headers_and_query_strings():
    event = {
        "request": {
            "url": "https://hub.example/auth/login?token=secret",
            "method": "POST",
            "query_string": "token=secret",
            "data": {"password": "hunter2"},
            "cookies": {"session": "abc"},
            "headers": {
                "Authorization": "Bearer secret",
                "cookie": "session=abc",
                "X-Api-Key": "k",
                "Proxy-Authorization": "Basic x",
                "User-Agent": "pytest",
            },
        },
        "breadcrumbs": {"values": [{"category": "httplib", "data": {"url": "https://api.example/x?key=1"}}]},
    }
    cleaned = app_main._sentry_before_send(event, {})
    request = cleaned["request"]
    assert "data" not in request
    assert "cookies" not in request
    assert "query_string" not in request
    assert request["url"] == "https://hub.example/auth/login"
    assert request["headers"] == {"User-Agent": "pytest"}
    assert request["method"] == "POST"
    assert cleaned["breadcrumbs"]["values"][0]["data"]["url"] == "https://api.example/x"


def test_before_send_keeps_events_without_request():
    event = {"message": "boom", "level": "error"}
    assert app_main._sentry_before_send(dict(event), None) == event
