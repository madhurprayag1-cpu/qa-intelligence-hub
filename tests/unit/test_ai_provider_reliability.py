"""Reliability of the real AI providers (roadmap P2-4), with fake HTTP only.

Every test injects an httpx.MockTransport, so nothing touches the network.
"""

import asyncio
import json
import logging
from pathlib import Path

import httpx
import pytest

from app.core import ai_provider
from app.core.ai_provider import (
    ClaudeProvider,
    GeminiProvider,
    OpenAIProvider,
    ProviderUnavailableError,
)

# Built at runtime so secret scanners do not flag a fake key in the source.
FAKE_KEY = "fake-" + "provider-key-123"
PROMPT = "confidential prompt text about PNR XJ42"

OK_BODIES = {
    "gemini": {"candidates": [{"content": {"parts": [{"text": "gemini answer"}]}}]},
    "claude": {"content": [{"type": "text", "text": "claude answer"}]},
    "openai": {"choices": [{"message": {"content": "openai answer"}}]},
}
PROVIDERS = {"gemini": GeminiProvider, "claude": ClaudeProvider, "openai": OpenAIProvider}


class Recorder:
    """Fake transport handler: replays a script of responses or exceptions."""

    def __init__(self, script):
        self.script = list(script)
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        step = self.script.pop(0) if len(self.script) > 1 else self.script[0]
        if isinstance(step, Exception):
            raise step
        return step


def build(name, handler, **options):
    sleeps: list[float] = []

    async def fake_sleep(seconds):
        sleeps.append(seconds)

    provider = PROVIDERS[name](
        api_key=FAKE_KEY,
        model="test-model",
        transport=httpx.MockTransport(handler),
        sleep=fake_sleep,
        **options,
    )
    return provider, sleeps


def ok(name):
    return httpx.Response(200, json=OK_BODIES[name])


def assert_no_secrets(text: str):
    assert FAKE_KEY not in text
    assert PROMPT not in text
    assert "googleapis.com" not in text


@pytest.mark.anyio
@pytest.mark.parametrize("name", PROVIDERS)
async def test_success_returns_parsed_answer(name):
    rec = Recorder([ok(name)])
    provider, sleeps = build(name, rec)
    res = await provider.generate(PROMPT)
    assert res.text == f"{name} answer"
    assert res.provider == name
    assert len(rec.requests) == 1
    assert sleeps == []


@pytest.mark.anyio
@pytest.mark.parametrize("name", PROVIDERS)
async def test_timeout_is_retried_then_raises_typed_error(name):
    rec = Recorder([httpx.ReadTimeout("read timed out")])
    provider, sleeps = build(name, rec)
    with pytest.raises(ProviderUnavailableError) as err:
        await provider.generate(PROMPT)
    assert err.value.reason == "timeout"
    assert err.value.provider == name
    assert err.value.attempts == 3
    assert len(rec.requests) == 3  # first attempt + MAX_RETRIES
    assert len(sleeps) == 2
    assert sleeps[0] < sleeps[1]  # exponential backoff
    assert_no_secrets(str(err.value))


@pytest.mark.anyio
@pytest.mark.parametrize("name", PROVIDERS)
async def test_429_then_success_returns_answer(name):
    rec = Recorder([httpx.Response(429, text="quota exhausted"), ok(name)])
    provider, sleeps = build(name, rec)
    res = await provider.generate(PROMPT)
    assert res.text == f"{name} answer"
    assert len(rec.requests) == 2
    assert len(sleeps) == 1


@pytest.mark.anyio
@pytest.mark.parametrize("name", PROVIDERS)
async def test_5xx_exhausted_raises_instead_of_returning_error_text(name):
    rec = Recorder([httpx.Response(503, text=f"overloaded, echo {FAKE_KEY} {PROMPT}")])
    provider, _ = build(name, rec)
    with pytest.raises(ProviderUnavailableError) as err:
        await provider.generate(PROMPT)
    assert err.value.reason == "upstream_error"
    assert err.value.status_code == 503
    assert err.value.attempts == 3
    assert err.value.retryable
    assert len(rec.requests) == 3
    # The upstream body is never copied into the error.
    assert "overloaded" not in str(err.value)
    assert_no_secrets(str(err.value))


@pytest.mark.anyio
@pytest.mark.parametrize("name", PROVIDERS)
@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(200, json={"unexpected": True}),
        httpx.Response(200, text="<html>not json</html>"),
        httpx.Response(200, json={"candidates": [], "content": [], "choices": []}),
        httpx.Response(200, json=["a list"]),
        httpx.Response(200, json={"candidates": ["text"], "content": "text", "choices": ["text"]}),
    ],
    ids=["missing-keys", "not-json", "empty-lists", "list-body", "text-items"],
)
async def test_malformed_response_raises_without_retry(name, response):
    rec = Recorder([response])
    provider, sleeps = build(name, rec)
    with pytest.raises(ProviderUnavailableError) as err:
        await provider.generate(PROMPT)
    assert err.value.reason == "malformed_response"
    assert not err.value.retryable
    assert len(rec.requests) == 1
    assert sleeps == []


@pytest.mark.anyio
@pytest.mark.parametrize("name", PROVIDERS)
@pytest.mark.parametrize("status", [400, 401, 403, 404])
async def test_non_retryable_4xx_is_not_retried(name, status):
    rec = Recorder([httpx.Response(status, text="bad key")])
    provider, sleeps = build(name, rec)
    with pytest.raises(ProviderUnavailableError) as err:
        await provider.generate(PROMPT)
    assert err.value.reason == "rejected"
    assert err.value.status_code == status
    assert len(rec.requests) == 1
    assert sleeps == []


@pytest.mark.anyio
@pytest.mark.parametrize("name", PROVIDERS)
async def test_transport_error_is_retried(name):
    rec = Recorder([httpx.ConnectError("refused"), ok(name)])
    provider, _ = build(name, rec)
    res = await provider.generate(PROMPT)
    assert res.text == f"{name} answer"
    assert len(rec.requests) == 2


@pytest.mark.anyio
@pytest.mark.parametrize("name", PROVIDERS)
async def test_overall_deadline_bounds_a_hanging_call(name):
    async def hang(request):
        await asyncio.sleep(5)
        return ok(name)

    provider = PROVIDERS[name](api_key=FAKE_KEY, transport=httpx.MockTransport(hang), deadline_s=0.05)
    loop = asyncio.get_running_loop()
    started = loop.time()
    with pytest.raises(ProviderUnavailableError) as err:
        await provider.generate(PROMPT)
    assert err.value.reason == "timeout"
    assert loop.time() - started < 1.0


@pytest.mark.anyio
async def test_retry_after_is_honoured_but_capped():
    rec = Recorder([httpx.Response(429, headers={"retry-after": "2"}), ok("claude")])
    provider, sleeps = build("claude", rec)
    await provider.generate(PROMPT)
    assert sleeps == [2.0]

    rec = Recorder([httpx.Response(429, headers={"retry-after": "3600"}), ok("claude")])
    provider, sleeps = build("claude", rec)
    await provider.generate(PROMPT)
    assert sleeps == [ai_provider.MAX_BACKOFF_S]


@pytest.mark.anyio
async def test_no_retry_when_backoff_would_pass_the_deadline():
    rec = Recorder([httpx.Response(503)])
    provider, sleeps = build("openai", rec, backoff_base_s=10.0, deadline_s=3.0)
    with pytest.raises(ProviderUnavailableError):
        await provider.generate(PROMPT)
    assert len(rec.requests) == 1
    assert sleeps == []


@pytest.mark.anyio
async def test_gemini_key_travels_in_header_not_url():
    rec = Recorder([ok("gemini")])
    provider, _ = build("gemini", rec)
    await provider.generate(PROMPT)
    request = rec.requests[0]
    assert FAKE_KEY not in str(request.url)
    assert "key=" not in str(request.url)
    assert request.headers["x-goog-api-key"] == FAKE_KEY


@pytest.mark.anyio
@pytest.mark.parametrize("name, parameter", [("claude", "max_tokens"), ("openai", "max_completion_tokens")])
async def test_output_token_cap_is_sent(name, parameter):
    rec = Recorder([ok(name)])
    provider, _ = build(name, rec)
    await provider.generate(PROMPT)
    assert json.loads(rec.requests[0].content)[parameter] == ai_provider.MAX_OUTPUT_TOKENS == 1024


@pytest.mark.anyio
async def test_gemini_output_token_cap_leaves_room_for_thinking():
    rec = Recorder([ok("gemini")])
    provider, _ = build("gemini", rec)
    await provider.generate(PROMPT)
    cap = json.loads(rec.requests[0].content)["generationConfig"]["maxOutputTokens"]
    assert cap == ai_provider.GEMINI_MAX_OUTPUT_TOKENS == 4096
    assert cap > ai_provider.MAX_OUTPUT_TOKENS, "Gemini counts thinking tokens in this cap"


def ended(name, reason, text="partial answer"):
    """A 200 answer that ended for ``reason``; ``text`` None leaves the text out, as the real APIs do."""
    if name == "gemini":
        content = {"role": "model"} if text is None else {"role": "model", "parts": [{"text": text}]}
        body = {"candidates": [{"content": content, "finishReason": reason}]}
    elif name == "claude":
        body = {"content": [] if text is None else [{"type": "text", "text": text}], "stop_reason": reason}
    else:
        body = {"choices": [{"message": {"content": text}, "finish_reason": reason}]}
    return httpx.Response(200, json=body)


CUT = [
    ("gemini", "MAX_TOKENS"),
    ("claude", "max_tokens"),
    ("claude", "model_context_window_exceeded"),
    ("openai", "length"),
]
NORMAL_END = [("gemini", "STOP"), ("claude", "end_turn"), ("claude", "stop_sequence"), ("openai", "stop")]
OTHER_END = [("gemini", "SAFETY"), ("claude", "refusal"), ("openai", "content_filter"), ("openai", None)]


@pytest.mark.anyio
@pytest.mark.parametrize(
    "name, reason, truncated",
    [(*case, True) for case in CUT] + [(*case, False) for case in NORMAL_END] + [(*case, None) for case in OTHER_END],
)
async def test_answer_says_whether_it_was_cut(name, reason, truncated):
    provider, _ = build(name, Recorder([ended(name, reason)]))
    answer = await provider.generate(PROMPT)
    assert answer.text == "partial answer"
    assert answer.truncated is truncated


@pytest.mark.anyio
@pytest.mark.parametrize("name", PROVIDERS)
async def test_answer_without_an_end_reason_is_not_called_complete(name):
    provider, _ = build(name, Recorder([ok(name)]))
    assert (await provider.generate(PROMPT)).truncated is None


@pytest.mark.anyio
@pytest.mark.parametrize("name, reason", CUT)
@pytest.mark.parametrize("text", [None, "", " \n"], ids=["no-text", "empty", "blank"])
async def test_answer_cut_to_nothing_has_its_own_reason(name, reason, text):
    rec = Recorder([ended(name, reason, text)])
    provider, sleeps = build(name, rec)
    with pytest.raises(ProviderUnavailableError) as err:
        await provider.generate(PROMPT)
    assert err.value.reason == "output_limit"
    assert not err.value.retryable, "the same request would hit the same limit"
    assert len(rec.requests) == 1
    assert sleeps == []


@pytest.mark.anyio
@pytest.mark.parametrize("name, reason", NORMAL_END)
async def test_missing_text_after_a_normal_end_is_still_malformed(name, reason):
    provider, _ = build(name, Recorder([ended(name, reason, None)]))
    with pytest.raises(ProviderUnavailableError) as err:
        await provider.generate(PROMPT)
    assert err.value.reason == "malformed_response"


def test_default_claude_model_is_the_evaluated_one():
    config = json.loads((Path(__file__).resolve().parents[2] / ".qa/live-llm-eval.json").read_text(encoding="utf-8"))
    assert ClaudeProvider(api_key=FAKE_KEY).model == config["default_models"]["claude"]


class _ListHandler(logging.Handler):
    def __init__(self):
        super().__init__(level=logging.DEBUG)
        self.records: list[logging.LogRecord] = []

    def emit(self, record):
        self.records.append(record)


@pytest.mark.anyio
@pytest.mark.parametrize("name", PROVIDERS)
async def test_failure_logs_never_contain_prompt_or_key(name):
    # Handlers attached directly, and loggers re-enabled: earlier tests (Alembic's
    # fileConfig) may disable existing loggers or stop propagation to caplog.
    handler = _ListHandler()
    watched = [logging.getLogger("qahub.ai_provider"), logging.getLogger("httpx")]
    saved = [(lg, lg.level, lg.disabled) for lg in watched]
    for lg in watched:
        lg.addHandler(handler)
        lg.setLevel(logging.DEBUG)
        lg.disabled = False
    try:
        rec = Recorder([httpx.Response(500, text=f"{FAKE_KEY} {PROMPT}")])
        provider, _ = build(name, rec)
        with pytest.raises(ProviderUnavailableError):
            await provider.generate(PROMPT, system="system secret instructions")
    finally:
        for lg, level, disabled in saved:
            lg.removeHandler(handler)
            lg.setLevel(level)
            lg.disabled = disabled
    ours = [r for r in handler.records if r.name == "qahub.ai_provider"]
    assert len(ours) == 3, "each failed attempt should be logged"
    # httpx's own request log included: the key is no longer in any URL.
    for record in handler.records:
        message = record.getMessage()
        assert FAKE_KEY not in message
        assert PROMPT not in message
        assert "system secret instructions" not in message


@pytest.mark.anyio
async def test_each_request_uses_explicit_connect_and_read_timeouts():
    seen = []

    def handler(request):
        seen.append(request.extensions["timeout"])
        return ok("openai")

    provider = OpenAIProvider(api_key=FAKE_KEY, transport=httpx.MockTransport(handler))
    await provider.generate(PROMPT)
    assert seen[0]["connect"] == ai_provider.CONNECT_TIMEOUT_S
    assert seen[0]["read"] == ai_provider.READ_TIMEOUT_S


def test_defaults_are_bounded():
    assert 0 < ai_provider.CONNECT_TIMEOUT_S <= ai_provider.READ_TIMEOUT_S
    assert ai_provider.READ_TIMEOUT_S < ai_provider.CALL_DEADLINE_S
    assert ai_provider.MAX_RETRIES == 2
    assert {429, 500, 502, 503, 504} <= ai_provider.RETRYABLE_STATUS
    assert 401 not in ai_provider.RETRYABLE_STATUS


def test_typed_error_stays_compatible_with_httpx_error_handlers():
    # ai-engine/run_live_llm_eval.py catches httpx.HTTPError; keep that working.
    err = ProviderUnavailableError("gemini", "timeout", attempts=3)
    assert isinstance(err, httpx.HTTPError)
    assert not isinstance(err, httpx.HTTPStatusError)
    assert str(err) == "gemini provider unavailable (timeout, 3 attempt(s))"


@pytest.mark.anyio
@pytest.mark.parametrize("name", PROVIDERS)
async def test_missing_key_still_uses_offline_mock_without_http(name):
    def handler(request):  # pragma: no cover - must never be called
        raise AssertionError("no HTTP call expected without a key")

    provider = PROVIDERS[name](api_key="", transport=httpx.MockTransport(handler))
    res = await provider.generate(PROMPT)
    assert "Mock" in res.text
