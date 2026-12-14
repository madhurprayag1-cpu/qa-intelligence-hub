"""The RAG business endpoint when the live AI provider times out or fails (gap review S11).

The real provider classes (Gemini, Claude, OpenAI) are used with a fake API
key; only their HTTP transport is replaced (``httpx.MockTransport``), so
their own timeout, status and error handling run unchanged. No request
leaves the machine.

Positive checks: a provider timeout never leaks the API key or the upstream
error to the caller, and the endpoint recovers on the next request once the
provider answers again.

Known gaps (today's behaviour, asserted so a fix must flip the test):

- KG-RES-AI-01 ``test_known_gap_claude_and_openai_timeout_is_generic_500``:
  a Claude/OpenAI timeout answers 500 "RAG query failed", not a retryable
  503/504.
- KG-RES-AI-02 ``test_known_gap_gemini_timeout_is_served_as_a_200_answer``:
  the Gemini provider swallows a timeout and the endpoint returns 200 with
  "[Gemini Error]: ..." as the answer, scored like a real answer. The same
  provider also returns an upstream 5xx body to the caller as the answer.
- KG-RES-AI-03 ``test_known_gap_rag_query_has_no_deadline_of_its_own``:
  the endpoint has no deadline; live calls are bounded only by the
  provider's 30 s httpx timeout, so a slow provider holds the request.
"""
from __future__ import annotations

import asyncio
import time

import httpx
import pytest
from fastapi.testclient import TestClient

from app.core.ai_provider import ClaudeProvider, GeminiProvider, OpenAIProvider
from app.main import app
from app.routers import ai as ai_router

SENTINEL_KEY = "resilience-fake-key-0000"
TIMEOUT_MESSAGE = "simulated provider read timeout"
QUESTION = {"question": "What is the baggage allowance for checked bags?"}
PROVIDER_ANSWER = "Checked bags follow the fare rules in the airline policy."
SLOW_PROVIDER_SECONDS = 0.4

PROVIDERS = {
    "gemini": GeminiProvider,
    "claude": ClaudeProvider,
    "openai": OpenAIProvider,
}


def _success_body(provider: str) -> dict:
    if provider == "gemini":
        return {"candidates": [{"content": {"parts": [{"text": PROVIDER_ANSWER}]}}]}
    if provider == "claude":
        return {"content": [{"type": "text", "text": PROVIDER_ANSWER}]}
    return {"choices": [{"message": {"role": "assistant", "content": PROVIDER_ANSWER}}]}


class FakeUpstream:
    """Controls what the provider's HTTP calls get back; records client settings."""

    def __init__(self, provider: str):
        self.provider = provider
        self.mode = "ok"
        self.calls = 0
        self.client_kwargs: list[dict] = []

    async def handle(self, request: httpx.Request) -> httpx.Response:
        self.calls += 1
        if self.mode == "timeout":
            raise httpx.ReadTimeout(TIMEOUT_MESSAGE, request=request)
        if self.mode == "unavailable":
            return httpx.Response(503, text="upstream overloaded: internal shard eu-7")
        if self.mode == "slow":
            await asyncio.sleep(SLOW_PROVIDER_SECONDS)
        return httpx.Response(200, json=_success_body(self.provider))


@pytest.fixture()
def api():
    with TestClient(app, raise_server_exceptions=False) as test_client:
        yield test_client


@pytest.fixture()
def live_provider(monkeypatch):
    """Install a real provider class with a fake key and a fake upstream."""
    installed: dict[str, FakeUpstream] = {}
    real_async_client = httpx.AsyncClient

    def install(name: str) -> FakeUpstream:
        upstream = FakeUpstream(name)
        installed["current"] = upstream

        def client_factory(*args, **kwargs):
            upstream.client_kwargs.append(dict(kwargs))
            kwargs["transport"] = httpx.MockTransport(upstream.handle)
            return real_async_client(*args, **kwargs)

        monkeypatch.setattr(httpx, "AsyncClient", client_factory)
        monkeypatch.setattr(ai_router._rag_pipeline, "ai", PROVIDERS[name](api_key=SENTINEL_KEY))
        return upstream

    return install


@pytest.mark.parametrize("provider", sorted(PROVIDERS))
def test_provider_timeout_never_leaks_key_or_upstream_error(api, live_provider, provider):
    upstream = live_provider(provider)
    upstream.mode = "timeout"

    response = api.post("/ai/rag/query", json=QUESTION)

    assert upstream.calls == 1
    assert SENTINEL_KEY not in response.text
    assert "Traceback" not in response.text
    if provider != "gemini":  # Gemini echoes the error text: see KG-RES-AI-02.
        assert TIMEOUT_MESSAGE not in response.text
        assert "ReadTimeout" not in response.text


@pytest.mark.parametrize("provider", sorted(PROVIDERS))
def test_rag_query_recovers_when_provider_answers_again(api, live_provider, provider):
    upstream = live_provider(provider)
    upstream.mode = "timeout"
    api.post("/ai/rag/query", json=QUESTION)

    upstream.mode = "ok"
    response = api.post("/ai/rag/query", json=QUESTION)

    assert response.status_code == 200
    body = response.json()
    assert body["answer"] == PROVIDER_ANSWER
    assert body["provider"] == provider
    assert body["refusal"] is False
    assert upstream.calls == 2


# --------------------------------------------------------------------------
# Known gaps: today's behaviour. A fix must change these assertions.
# --------------------------------------------------------------------------


@pytest.mark.parametrize("provider", ["claude", "openai"])
def test_known_gap_claude_and_openai_timeout_is_generic_500(api, live_provider, provider):
    """KG-RES-AI-01: should be a retryable 503/504; today it is a generic 500."""
    upstream = live_provider(provider)
    upstream.mode = "timeout"

    response = api.post("/ai/rag/query", json=QUESTION)

    assert upstream.calls == 1
    assert response.status_code == 500
    assert response.json() == {"detail": "RAG query failed. See server logs."}
    assert "retry-after" not in response.headers


def test_known_gap_gemini_timeout_is_served_as_a_200_answer(api, live_provider):
    """KG-RES-AI-02: a timeout or upstream 5xx comes back as a successful answer."""
    upstream = live_provider("gemini")

    upstream.mode = "timeout"
    timed_out = api.post("/ai/rag/query", json=QUESTION)
    assert timed_out.status_code == 200
    body = timed_out.json()
    assert body["answer"] == f"[Gemini Error]: {TIMEOUT_MESSAGE}"
    assert body["refusal"] is False
    assert body["provider"] == "gemini"

    upstream.mode = "unavailable"
    unavailable = api.post("/ai/rag/query", json=QUESTION)
    assert unavailable.status_code == 200
    assert unavailable.json()["answer"].startswith("[Gemini API Error 503]: upstream overloaded")


@pytest.mark.parametrize("provider", sorted(PROVIDERS))
def test_known_gap_rag_query_has_no_deadline_of_its_own(api, live_provider, provider):
    """KG-RES-AI-03: only the provider's 30 s httpx timeout bounds a live call."""
    upstream = live_provider(provider)
    upstream.mode = "slow"

    started = time.perf_counter()
    response = api.post("/ai/rag/query", json=QUESTION)
    elapsed = time.perf_counter() - started

    assert response.status_code == 200
    assert response.json()["answer"] == PROVIDER_ANSWER
    assert elapsed >= SLOW_PROVIDER_SECONDS
    assert [kwargs.get("timeout") for kwargs in upstream.client_kwargs] == [30.0]
