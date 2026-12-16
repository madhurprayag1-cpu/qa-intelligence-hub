"""The RAG business endpoint when the live AI provider times out or fails (gap review S11).

The real provider classes (Gemini, Claude, OpenAI) are used with a fake API
key; only their HTTP transport is replaced (``httpx.MockTransport`` passed
through the providers' own ``transport=`` option) and their backoff sleep is a
no-op, so their timeout, retry, deadline and error handling run unchanged. No
request leaves the machine.

Behaviour checked (formerly known gaps KG-RES-AI-01..03, fixed by the provider
reliability policy in core/ai_provider.py and the error mapping in routers/ai.py):

- a provider timeout, transport error, 429 or 5xx answers 503 with Retry-After,
  for every provider (Gemini no longer serves "[Gemini Error]: ..." as a 200
  answer; Claude/OpenAI no longer answer a generic 500);
- a provider error a retry will not fix (bad key, malformed answer) answers 502;
- retries are bounded, and the whole call has a deadline, so a slow provider
  cannot hold the request;
- nothing in the response or the logs carries the key, the upstream error or body;
- the endpoint recovers on the next request once the provider answers again.
"""

from __future__ import annotations

import asyncio
import logging
import time

import httpx
import pytest
from fastapi.testclient import TestClient

from app.core import ai_provider
from app.core.ai_provider import ClaudeProvider, GeminiProvider, OpenAIProvider
from app.main import app
from app.routers import ai as ai_router

SENTINEL_KEY = "resilience-fake-key-0000"
TIMEOUT_MESSAGE = "simulated provider read timeout"
UPSTREAM_BODY = "upstream overloaded: internal shard eu-7"
QUESTION = {"question": "What is the baggage allowance for checked bags?"}
PROVIDER_ANSWER = "Checked bags follow the fare rules in the airline policy."
SLOW_PROVIDER_SECONDS = 0.6
SHORT_DEADLINE_SECONDS = 0.2

PROVIDERS = {
    "gemini": GeminiProvider,
    "claude": ClaudeProvider,
    "openai": OpenAIProvider,
}

BUSY = {"detail": ai_router.AI_PROVIDER_BUSY_DETAIL}
FAILED = {"detail": ai_router.AI_PROVIDER_FAILED_DETAIL}


def _success_body(provider: str) -> dict:
    if provider == "gemini":
        return {"candidates": [{"content": {"parts": [{"text": PROVIDER_ANSWER}]}}]}
    if provider == "claude":
        return {"content": [{"type": "text", "text": PROVIDER_ANSWER}]}
    return {"choices": [{"message": {"role": "assistant", "content": PROVIDER_ANSWER}}]}


class FakeUpstream:
    """Controls what the provider's HTTP calls get back; records each request."""

    def __init__(self, provider: str):
        self.provider = provider
        self.mode = "ok"
        self.requests: list[httpx.Request] = []

    @property
    def calls(self) -> int:
        return len(self.requests)

    async def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.mode == "timeout":
            raise httpx.ReadTimeout(TIMEOUT_MESSAGE, request=request)
        if self.mode == "connect_error":
            raise httpx.ConnectError(TIMEOUT_MESSAGE, request=request)
        if self.mode == "unavailable":
            return httpx.Response(503, text=UPSTREAM_BODY)
        if self.mode == "rate_limited":
            return httpx.Response(429, text=UPSTREAM_BODY)
        if self.mode == "bad_key":
            return httpx.Response(401, text=UPSTREAM_BODY)
        if self.mode == "malformed":
            return httpx.Response(200, json={"unexpected": UPSTREAM_BODY})
        if self.mode == "slow":
            await asyncio.sleep(SLOW_PROVIDER_SECONDS)
        return httpx.Response(200, json=_success_body(self.provider))


async def _no_sleep(_: float) -> None:
    return None


@pytest.fixture()
def api():
    with TestClient(app, raise_server_exceptions=False) as test_client:
        yield test_client


@pytest.fixture()
def live_provider(monkeypatch):
    """Install a real provider class with a fake key and a fake upstream."""

    def install(name: str, **http_options) -> FakeUpstream:
        upstream = FakeUpstream(name)
        options = {"transport": httpx.MockTransport(upstream.handle), "sleep": _no_sleep}
        options.update(http_options)
        provider = PROVIDERS[name](api_key=SENTINEL_KEY, **options)
        monkeypatch.setattr(ai_router._rag_pipeline, "ai", provider)
        return upstream

    return install


def _assert_nothing_leaks(text: str) -> None:
    for secret in (SENTINEL_KEY, TIMEOUT_MESSAGE, UPSTREAM_BODY, "ReadTimeout", "Traceback"):
        assert secret not in text


@pytest.mark.parametrize("provider", sorted(PROVIDERS))
def test_provider_timeout_never_leaks_key_or_upstream_error(api, live_provider, provider, caplog):
    upstream = live_provider(provider)
    upstream.mode = "timeout"

    with caplog.at_level(logging.DEBUG):
        response = api.post("/ai/rag/query", json=QUESTION)

    assert response.status_code == 503
    _assert_nothing_leaks(response.text)
    _assert_nothing_leaks(" ".join(str(header) for header in response.headers.items()))
    for record in caplog.records:
        _assert_nothing_leaks(record.getMessage())
        _assert_nothing_leaks(repr(record.__dict__))
    # The key goes in a header, never in the URL (Gemini used ?key= before).
    assert all(SENTINEL_KEY not in str(request.url) for request in upstream.requests)


@pytest.mark.parametrize("provider", sorted(PROVIDERS))
def test_provider_timeout_is_a_retryable_503_after_bounded_retries(api, live_provider, provider):
    """Was KG-RES-AI-01 (Claude/OpenAI: generic 500) and KG-RES-AI-02 (Gemini: 200 answer)."""
    upstream = live_provider(provider)
    upstream.mode = "timeout"

    response = api.post("/ai/rag/query", json=QUESTION)

    assert response.status_code == 503
    assert response.json() == BUSY
    assert response.headers["retry-after"] == str(ai_router.AI_PROVIDER_RETRY_AFTER_SECONDS)
    assert upstream.calls == 1 + ai_provider.MAX_RETRIES


@pytest.mark.parametrize("mode", ["unavailable", "rate_limited", "connect_error"])
@pytest.mark.parametrize("provider", sorted(PROVIDERS))
def test_transient_provider_failure_is_a_503_not_an_answer(api, live_provider, provider, mode):
    """Was KG-RES-AI-02: Gemini returned the upstream 5xx body as the answer."""
    upstream = live_provider(provider)
    upstream.mode = mode

    response = api.post("/ai/rag/query", json=QUESTION)

    assert response.status_code == 503
    assert response.json() == BUSY
    assert "retry-after" in response.headers
    assert "answer" not in response.json()
    assert UPSTREAM_BODY not in response.text
    assert upstream.calls == 1 + ai_provider.MAX_RETRIES


@pytest.mark.parametrize("mode", ["bad_key", "malformed"])
@pytest.mark.parametrize("provider", sorted(PROVIDERS))
def test_non_retryable_provider_failure_is_a_502_without_retry(api, live_provider, provider, mode):
    upstream = live_provider(provider)
    upstream.mode = mode

    response = api.post("/ai/rag/query", json=QUESTION)

    assert response.status_code == 502
    assert response.json() == FAILED
    assert "retry-after" not in response.headers
    _assert_nothing_leaks(response.text)
    assert upstream.calls == 1


@pytest.mark.parametrize("provider", sorted(PROVIDERS))
def test_rag_query_is_bounded_by_the_provider_deadline(api, live_provider, provider):
    """Was KG-RES-AI-03: a slow provider held the request for the full httpx timeout."""
    upstream = live_provider(provider, deadline_s=SHORT_DEADLINE_SECONDS)
    upstream.mode = "slow"

    started = time.perf_counter()
    response = api.post("/ai/rag/query", json=QUESTION)
    elapsed = time.perf_counter() - started

    assert response.status_code == 503
    assert response.json() == BUSY
    assert elapsed < SLOW_PROVIDER_SECONDS
    assert upstream.calls == 1


def test_default_provider_policy_has_a_total_deadline():
    """Real providers (no test options) get the module's timeouts and deadline."""
    for provider_class in PROVIDERS.values():
        provider = provider_class(api_key=SENTINEL_KEY)
        assert provider.deadline_s == ai_provider.CALL_DEADLINE_S
        assert provider.read_timeout_s == ai_provider.READ_TIMEOUT_S
        assert provider.connect_timeout_s == ai_provider.CONNECT_TIMEOUT_S
        assert provider.max_retries == ai_provider.MAX_RETRIES
    assert ai_provider.CONNECT_TIMEOUT_S <= ai_provider.READ_TIMEOUT_S <= ai_provider.CALL_DEADLINE_S


@pytest.mark.parametrize("provider", sorted(PROVIDERS))
def test_rag_query_recovers_when_provider_answers_again(api, live_provider, provider):
    upstream = live_provider(provider)
    upstream.mode = "timeout"
    failed = api.post("/ai/rag/query", json=QUESTION)
    assert failed.status_code == 503
    calls_while_down = upstream.calls

    upstream.mode = "ok"
    response = api.post("/ai/rag/query", json=QUESTION)

    assert response.status_code == 200
    body = response.json()
    assert body["answer"] == PROVIDER_ANSWER
    assert body["provider"] == provider
    assert body["refusal"] is False
    assert upstream.calls == calls_while_down + 1
