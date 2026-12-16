"""The smoke's rate-limit checks pass against the real app, and the POST burst writes nothing (W22 SM-1, SM-2).

Runs each ``rate_limit_checks`` entry of ``.qa/deploy-smoke.json`` (profile
``production``) through the FastAPI app with the public-demo production guard
on, with the smoke tool's own burst logic, on one fake clock shared by the
smoke and the shared limiter (no sleeps).

SM-2 proof for POST /qa: the limiter is a router dependency, which FastAPI
resolves before it validates the request body. The smoke's body (a JSON array)
fails validation of every listed route, so each request is counted and then
rejected with 422 before the handler runs. The tests show that the only table
whose row count changes is the limiter's own ``rate_limit_counters`` and that
no route handler is entered.
"""

from __future__ import annotations

from typing import Optional
from urllib.parse import urlsplit

import pytest
from sqlalchemy import inspect, text

import deploy_smoke
from app.core import rate_limit
from app.core.config import settings
from app.core.production_safety import ProductionSafetyMiddleware

WINDOW_START = 1_800_000_000.0  # a multiple of 60
BASE = "https://qa-intelligence-hub-flax.vercel.app"
CHECKS = {
    c["name"]: c for c in deploy_smoke.load_profile(deploy_smoke.DEFAULT_CONFIG, "production")["rate_limit_checks"]
}
AI = CHECKS["ai-rate-limit-same-ip"]
QA = CHECKS["qa-post-rate-limit-same-ip"]


class Clock:
    def __init__(self) -> None:
        self.now = WINDOW_START + 37.0

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


@pytest.fixture
def clock(monkeypatch) -> Clock:
    fake = Clock()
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
def no_handler(monkeypatch):
    """Fail the test if any /qa route handler the POST burst targets is entered."""
    from app.routers.qa import pipeline

    def entered(*_a, **_k):
        raise AssertionError("a /qa route handler ran for a request the smoke expects to be rejected")

    monkeypatch.setattr(pipeline, "select_regression_tests", entered)
    monkeypatch.setattr(pipeline.ReportingAgent, "execute", entered)
    monkeypatch.setattr(pipeline.UIHealingAgent, "execute", entered)


def _sender(client, clock: Clock, statuses: list):
    def send(url: str, method: str, payload: Optional[bytes]) -> deploy_smoke.HttpResult:
        parts = urlsplit(url)
        assert f"{parts.scheme}://{parts.netloc}" == BASE
        response = client.request(
            method, parts.path, content=payload, headers={"content-type": "application/json"} if payload else None
        )
        clock.now += 0.2
        statuses.append(response.status_code)
        return deploy_smoke.HttpResult(
            response.status_code, {k.lower(): v for k, v in response.headers.items()}, response.content, 1.0
        )

    return send


def _row_counts(db_session) -> dict:
    tables = inspect(db_session.get_bind()).get_table_names()
    return {t: db_session.execute(text(f'SELECT COUNT(*) FROM "{t}"')).scalar_one() for t in tables}


def _qa_bucket_count(db_session) -> int:
    key = rate_limit.client_key("testclient")
    return int(
        db_session.execute(
            text(
                "SELECT COALESCE(SUM(request_count), 0) FROM rate_limit_counters WHERE bucket = :b AND client_key = :k"
            ),
            {"b": rate_limit.QA_POST_BUCKET, "k": key},
        ).scalar_one()
    )


def test_ai_check_passes_against_the_production_guarded_app(client, production):
    statuses: list = []
    result = deploy_smoke.run_rate_limit_check(
        BASE, AI, _sender(client, production, statuses), production, production.sleep
    )
    assert result.passed, (result.failures, result.notes)
    assert statuses == [200] * 20 + [429]
    assert result.attempts == 1


def test_qa_post_check_passes_and_writes_nothing(client, production, no_handler, db_session):
    before = _row_counts(db_session)
    statuses: list = []
    result = deploy_smoke.run_rate_limit_check(
        BASE, QA, _sender(client, production, statuses), production, production.sleep
    )

    assert result.passed, (result.failures, result.notes)
    assert statuses == [422] * 30 + [429]
    # Retry-After 52 = whole seconds to the window end (burst from second 2, 31 x 0.2 s):
    # the shared limiter answered, not the guard's per-path limiter (always "60").
    assert "Retry-After '52'" in result.notes[0]
    db_session.expire_all()
    after = _row_counts(db_session)
    changed = {t for t in before if before[t] != after[t]}
    assert changed <= {"rate_limit_counters"}, changed
    # All 31 requests were counted, although each was rejected before its handler.
    assert _qa_bucket_count(db_session) == 31


def test_each_rejected_post_is_counted_by_the_limiter(client, production, no_handler, db_session):
    for index, path in enumerate(QA["paths"], start=1):
        response = client.post(path, json=QA["json_body"])
        assert response.status_code == 422, path
        assert _qa_bucket_count(db_session) == index


def test_unauthenticated_post_is_counted_before_body_validation(client, production, no_handler, db_session):
    """No route the burst targets needs auth; a request with no credentials is counted, then rejected."""
    response = client.post(QA["paths"][0], json=QA["json_body"], headers={"Authorization": ""})
    assert response.status_code == 422
    assert _qa_bucket_count(db_session) == 1


def test_malformed_json_is_not_counted(client, production, db_session):
    # FastAPI parses JSON before it resolves dependencies, so unparseable bytes
    # are rejected uncounted: that is why the smoke sends valid JSON ([]).
    response = client.post(QA["paths"][0], content=b"{not json", headers={"content-type": "application/json"})
    assert response.status_code == 422
    assert _qa_bucket_count(db_session) == 0


def test_non_allowlisted_qa_post_is_refused_by_the_guard_and_not_counted(client, production, db_session):
    # Other POST /qa routes are refused (403) by the production guard before
    # routing, so the limiter never sees them: they cannot prove the limit.
    response = client.post("/qa/test-runner/execute", json={})
    assert response.status_code == 403
    assert _qa_bucket_count(db_session) == 0
