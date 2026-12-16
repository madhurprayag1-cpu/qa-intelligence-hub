"""App-level rate limits through the API (W21 RL1, acceptance RL-1..RL-8).

/ai/* = 20 requests per minute per client (all methods, one bucket); POST /qa/*
= 30 per minute per client (one bucket; GETs not counted); 429 + Retry-After.
Production policy is switched on the same way as tests/security/test_production_safety.py
(settings.environment = "production" + ProductionSafetyMiddleware.reset_rate_limits()).
The shared limiter gets a fake clock (no sleeps). Client IPs are synthetic
(RFC 5737 documentation ranges).
"""

from __future__ import annotations

import logging

import pytest
from sqlalchemy import text

from app.core import rate_limit
from app.core.config import settings
from app.core.production_safety import ProductionSafetyMiddleware

WINDOW_START = 1_800_000_000.0  # a multiple of 60
DETAIL = "Request limit exceeded. Please retry later."
GROUNDEDNESS = {"answer": "Bags cost 35 EUR.", "context": "Bags cost 35 EUR."}
SELF_HEAL = {"broken_selector": "#buy", "dom_snippet": "<button id='buy-now'>Buy</button>"}
QA_POSTS = (
    ("/qa/self-heal/selector", SELF_HEAL),
    ("/qa/regression/impact", {"changed_files": ["backend/app/routers/ai.py"]}),
    ("/qa/reporting/release-report", {}),
)


class FakeClock:
    def __init__(self, now: float = WINDOW_START) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock(monkeypatch) -> FakeClock:
    fake = FakeClock()
    monkeypatch.setattr(rate_limit, "shared_limiter", rate_limit.SharedRateLimiter(clock=fake))
    return fake


@pytest.fixture
def production(monkeypatch, clock):
    monkeypatch.setattr(settings, "environment", "production")
    monkeypatch.delenv("VERCEL", raising=False)
    monkeypatch.delenv("VERCEL_ENV", raising=False)
    ProductionSafetyMiddleware.reset_rate_limits()
    yield clock
    ProductionSafetyMiddleware.reset_rate_limits()


@pytest.fixture
def on_vercel(production, monkeypatch):
    monkeypatch.setenv("VERCEL", "1")
    monkeypatch.setenv("VERCEL_ENV", "production")
    return production


def _qa_post(client, i: int, **kwargs):
    path, body = QA_POSTS[i % len(QA_POSTS)]
    return client.post(path, json=body, **kwargs)


def _assert_limited(response, retry_after: str = "60") -> None:
    assert response.status_code == 429
    assert response.json() == {"detail": DETAIL}
    assert response.headers["Retry-After"] == retry_after


def test_defaults_match_the_agreed_limits():
    assert rate_limit.RateLimitSettings().ai_per_minute == 20
    assert rate_limit.RateLimitSettings().qa_post_per_minute == 30
    assert rate_limit.RateLimitSettings().window_seconds == 60


def test_limits_are_configurable_from_the_environment(monkeypatch):
    monkeypatch.setenv("RATE_LIMIT_AI_PER_MINUTE", "7")
    monkeypatch.setenv("RATE_LIMIT_QA_POST_PER_MINUTE", "9")
    configured = rate_limit.RateLimitSettings()
    assert (configured.ai_per_minute, configured.qa_post_per_minute) == (7, 9)


def test_rl1_twenty_ai_requests_pass_the_twenty_first_is_429(client, production):
    responses = [client.get("/ai/providers") for _ in range(20)]
    assert {r.status_code for r in responses} == {200}
    _assert_limited(client.get("/ai/providers"))

    production.now = WINDOW_START + 15.5
    _assert_limited(client.get("/ai/providers"), retry_after="45")  # seconds to window end


def test_rl1_ai_budget_is_shared_across_methods_and_paths(client, production):
    statuses = [client.get("/ai/providers").status_code for _ in range(7)]
    statuses += [client.get("/ai/rag/knowledge").status_code for _ in range(6)]
    statuses += [client.post("/ai/evaluate/groundedness", json=GROUNDEDNESS).status_code for _ in range(7)]
    assert 429 not in statuses and len(statuses) == 20
    _assert_limited(client.post("/ai/evaluate/groundedness", json=GROUNDEDNESS))
    _assert_limited(client.get("/ai/rag/knowledge"))


def test_rl2_thirty_qa_posts_pass_the_thirty_first_is_429(client, production):
    statuses = [_qa_post(client, i).status_code for i in range(30)]
    assert 429 not in statuses
    assert statuses[0] == 200  # a real, allowlisted POST went through
    _assert_limited(_qa_post(client, 30))


def test_rl2_qa_gets_are_not_counted_or_limited(client, production):
    # 40 GETs first: none limited, and none spend the POST budget.
    gets = [client.get("/qa/layers").status_code for _ in range(40)]
    assert set(gets) == {200}
    assert 429 not in [_qa_post(client, i).status_code for i in range(30)]
    _assert_limited(_qa_post(client, 30))
    # With the POST budget spent, GETs on both /qa routers still pass.
    assert client.get("/qa/layers").status_code == 200
    assert client.get("/qa/llm-eval/latest").status_code == 200


def test_rl3_budget_is_available_again_after_the_window(client, production):
    assert {client.get("/ai/providers").status_code for _ in range(20)} == {200}
    _assert_limited(client.get("/ai/providers"))
    production.now = WINDOW_START + 60
    assert client.get("/ai/providers").status_code == 200


def test_rl5_vercel_client_ip_header_separates_budgets(client, on_vercel):
    first = {"x-vercel-forwarded-for": "198.51.100.7"}
    second = {"x-vercel-forwarded-for": "198.51.100.8"}
    assert {client.get("/ai/providers", headers=first).status_code for _ in range(20)} == {200}
    _assert_limited(client.get("/ai/providers", headers=first))
    assert client.get("/ai/providers", headers=second).status_code == 200


def test_rl5_spoofed_x_forwarded_for_entries_cannot_reset_a_budget(client, on_vercel):
    def request(i: int):
        return client.get(
            "/ai/providers",
            headers={"x-vercel-forwarded-for": "198.51.100.9", "x-forwarded-for": f"203.0.113.{i}, 198.51.100.9"},
        )

    assert {request(i).status_code for i in range(20)} == {200}
    _assert_limited(request(99))
    _assert_limited(
        client.get("/ai/providers", headers={"x-vercel-forwarded-for": "198.51.100.9", "x-forwarded-for": "192.0.2.1"})
    )


def test_rl5_x_real_ip_is_used_when_the_vercel_header_is_absent(client, on_vercel):
    headers = {"x-real-ip": "198.51.100.10"}
    assert {client.get("/ai/providers", headers=headers).status_code for _ in range(20)} == {200}
    _assert_limited(client.get("/ai/providers", headers=headers))
    assert client.get("/ai/providers", headers={"x-real-ip": "198.51.100.11"}).status_code == 200


def test_rl5_vercel_headers_are_ignored_off_vercel(client, production):
    """Off Vercel any client could send these headers, so the socket peer is the key."""
    statuses = [
        client.get("/ai/providers", headers={"x-vercel-forwarded-for": f"203.0.113.{i}"}).status_code for i in range(21)
    ]
    assert statuses == [200] * 20 + [429]


def test_rl6_missing_table_falls_back_and_never_500s(client, on_vercel, monkeypatch, caplog):
    monkeypatch.setattr(
        rate_limit,
        "_UPSERT",
        text(
            "INSERT INTO rate_limit_counters_absent (bucket, client_key, window_start, request_count) "
            "VALUES (:bucket, :client_key, :window_start, 1) RETURNING request_count"
        ),
    )
    ip = "198.51.100.12"
    with caplog.at_level(logging.WARNING, logger="qahub.rate_limit"):
        statuses = [client.get("/ai/providers", headers={"x-vercel-forwarded-for": ip}).status_code for _ in range(21)]
        qa = [_qa_post(client, i, headers={"x-vercel-forwarded-for": ip}).status_code for i in range(31)]

    assert statuses == [200] * 20 + [429]
    assert 500 not in qa and qa[-1] == 429 and 429 not in qa[:-1]
    warnings = [r.getMessage() for r in caplog.records if r.name == "qahub.rate_limit"]
    assert len(warnings) == 1
    assert ip not in warnings[0]


def test_rl7_no_raw_ip_is_stored(client, on_vercel, db_session):
    ip = "198.51.100.13"
    assert client.get("/ai/providers", headers={"x-vercel-forwarded-for": ip}).status_code == 200
    assert _qa_post(client, 0, headers={"x-vercel-forwarded-for": ip}).status_code == 200

    key = rate_limit.client_key(ip)
    rows = db_session.execute(
        text("SELECT bucket, client_key, window_start, request_count FROM rate_limit_counters WHERE client_key = :k"),
        {"k": key},
    ).all()
    assert sorted(row.bucket for row in rows) == sorted([rate_limit.AI_BUCKET, rate_limit.QA_POST_BUCKET])
    assert all(row.request_count == 1 and row.window_start == int(WINDOW_START) for row in rows)
    with_ip = db_session.execute(
        text("SELECT COUNT(*) FROM rate_limit_counters WHERE client_key LIKE :ip OR bucket LIKE :ip"),
        {"ip": f"%{ip}%"},
    ).scalar_one()
    assert with_ip == 0


def test_rl8_no_limiting_outside_production(client, monkeypatch):
    monkeypatch.setattr(settings, "environment", "development")
    monkeypatch.delenv("VERCEL", raising=False)
    monkeypatch.delenv("VERCEL_ENV", raising=False)

    def must_not_run(*args, **kwargs):
        raise AssertionError("the shared limiter ran outside production")

    monkeypatch.setattr(rate_limit.shared_limiter, "hit", must_not_run)
    ProductionSafetyMiddleware.reset_rate_limits()
    try:
        assert {client.get("/ai/providers").status_code for _ in range(25)} == {200}
        assert 429 not in {_qa_post(client, i).status_code for i in range(35)}
    finally:
        ProductionSafetyMiddleware.reset_rate_limits()
