"""Hermetic tests for the opt-in live-LLM evaluation (ai-engine/run_live_llm_eval.py).

No test calls a real model: providers are stubs or httpx mock transports.
"""
import json

import httpx
import pytest

import run_live_llm_eval as live
from app.core.ai_provider import AIProvider, AIResponse, MockAIProvider
from rag_dataset import get_evaluation_dataset


def _config(tmp_path, **overrides):
    config = json.loads(live.DEFAULT_CONFIG.read_text())
    config.update(overrides)
    path = tmp_path / "live.json"
    path.write_text(json.dumps(config))
    return path


def _settings(tmp_path, env=None, **overrides):
    return live.load_settings(_config(tmp_path, **overrides), env or {})


class GroundedStub(AIProvider):
    """Answers from the retrieved context, like a well-behaved model."""

    def __init__(self):
        self.delegate = MockAIProvider(model_name="stub")
        self.calls = 0

    async def generate(self, prompt, system=None, temperature=0.0):
        self.calls += 1
        return await self.delegate.generate(prompt, system=system, temperature=temperature)


class FixedTextStub(AIProvider):
    def __init__(self, text):
        self.text = text

    async def generate(self, prompt, system=None, temperature=0.0):
        return AIResponse(text=self.text, model="stub", provider="stub")


class RaisingStub(AIProvider):
    def __init__(self, error):
        self.error = error

    async def generate(self, prompt, system=None, temperature=0.0):
        raise self.error


def test_repository_config_is_valid_and_priced(tmp_path):
    settings = live.load_settings(live.DEFAULT_CONFIG, {})
    assert settings.provider in live.PROVIDER_CLASSES
    assert settings.input_price > 0 and settings.output_price > 0
    assert 0 < settings.budget_usd <= 10


def test_missing_api_key_skips_without_calling_a_model(tmp_path, monkeypatch):
    def fail(*_args, **_kwargs):
        raise AssertionError("no provider may be constructed without a key")

    monkeypatch.setitem(live.PROVIDER_CLASSES, "claude", fail)
    out = tmp_path / "report.json"
    code = live.main(["--output-json", str(out)], env={"LIVE_LLM_EVAL_PROVIDER": "claude"})
    report = json.loads(out.read_text())
    assert code == 0
    assert report["status"] == "skipped"
    assert "ANTHROPIC_API_KEY" in report["reason"] and "not a pass" in report["reason"]


def test_unpriced_model_is_refused(tmp_path):
    with pytest.raises(live.ConfigError, match="No price configured"):
        _settings(tmp_path, env={"LIVE_LLM_EVAL_MODEL": "unpriced-model"})
    code = live.main(["--config", str(_config(tmp_path))],
                     env={"LIVE_LLM_EVAL_MODEL": "unpriced-model", "ANTHROPIC_API_KEY": "x"})
    assert code == 2


@pytest.mark.parametrize("budget", ["0", "-1", "11", "abc"])
def test_invalid_budget_is_refused(tmp_path, budget):
    with pytest.raises(live.ConfigError):
        _settings(tmp_path, env={"LIVE_LLM_EVAL_BUDGET_USD": budget})


def test_unknown_provider_is_refused(tmp_path):
    with pytest.raises(live.ConfigError, match="Unknown provider"):
        _settings(tmp_path, env={"LIVE_LLM_EVAL_PROVIDER": "acme"})


@pytest.mark.anyio
async def test_grounded_model_passes_and_reports_usage(tmp_path):
    settings = _settings(tmp_path)
    stub = GroundedStub()
    report = await live.run_live_eval(settings, stub)
    assert report["status"] == "passed", report["reason"]
    assert report["evaluated_cases"] == report["total_cases"] == len(get_evaluation_dataset())
    # Refusal cases are decided by retrieval, so only answerable cases cost a call.
    assert 0 < report["usage"]["model_calls"] == stub.calls < report["total_cases"]
    assert 0 < report["usage"]["cost_usd_est"] <= settings.budget_usd


@pytest.mark.anyio
async def test_budget_stops_the_run_before_overspending(tmp_path):
    # One worst-case call costs ~ (prompt + 1024 output tokens) at these prices.
    settings = _settings(
        tmp_path,
        budget_usd=0.0001,
        pricing_usd_per_million_tokens={"claude-haiku-4-5": {"input": 10.0, "output": 50.0}},
    )
    stub = GroundedStub()
    report = await live.run_live_eval(settings, stub)
    assert report["status"] == "budget_exhausted"
    assert report["not_run_cases"], "remaining cases must be listed as not run"
    assert report["usage"]["cost_usd_est"] <= settings.budget_usd
    assert stub.calls == report["usage"]["model_calls"]


@pytest.mark.anyio
async def test_hallucinating_model_fails_thresholds(tmp_path):
    settings = _settings(tmp_path)
    report = await live.run_live_eval(
        settings, FixedTextStub("Passengers receive a free unicorn upgrade on Mars routes.")
    )
    assert report["status"] == "failed"
    assert report["thresholds"]["groundedness"]["passed"] is False


@pytest.mark.anyio
async def test_error_text_from_provider_is_an_error_not_an_answer(tmp_path):
    settings = _settings(tmp_path)
    report = await live.run_live_eval(
        settings, FixedTextStub("[Gemini API Error 429]: quota exhausted")
    )
    assert report["status"] == "provider_error"
    assert "429" in report["reason"]


@pytest.mark.anyio
async def test_http_errors_are_reported_without_request_details(tmp_path):
    settings = _settings(tmp_path)
    request = httpx.Request("POST", "https://example.test/v1?key=SECRET-KEY")
    error = httpx.HTTPStatusError("boom", request=request, response=httpx.Response(401, request=request))
    report = await live.run_live_eval(settings, RaisingStub(error))
    assert report["status"] == "provider_error"
    assert "HTTP 401" in report["reason"]
    assert "SECRET-KEY" not in json.dumps(report)


@pytest.mark.anyio
async def test_http_error_reports_provider_error_type_and_message(tmp_path):
    settings = _settings(tmp_path)
    request = httpx.Request("POST", "https://example.test/v1?key=SECRET-KEY")
    body = {"type": "error", "error": {"type": "invalid_request_error",
                                       "message": "Your credit balance is too low."}}
    error = httpx.HTTPStatusError(
        "boom", request=request, response=httpx.Response(400, request=request, json=body)
    )
    report = await live.run_live_eval(settings, RaisingStub(error))
    assert report["status"] == "provider_error"
    assert "HTTP 400" in report["reason"]
    assert "invalid_request_error: Your credit balance is too low." in report["reason"]
    assert "SECRET-KEY" not in json.dumps(report)


@pytest.mark.anyio
async def test_http_error_detail_redacts_keys_and_is_bounded(tmp_path):
    settings = _settings(tmp_path)
    request = httpx.Request("POST", "https://example.test/v1")
    body = {"error": {"status": "INVALID_ARGUMENT",
                      "message": "bad key sk-ant-api03-abcdefghijklmnop " + "x" * 500}}
    error = httpx.HTTPStatusError(
        "boom", request=request, response=httpx.Response(400, request=request, json=body)
    )
    report = await live.run_live_eval(settings, RaisingStub(error))
    assert "INVALID_ARGUMENT" in report["reason"]
    assert "sk-ant-api03" not in json.dumps(report)
    assert "[REDACTED]" in report["reason"]
    assert len(report["reason"]) < 400


@pytest.mark.anyio
async def test_http_error_with_non_json_body_keeps_status_only(tmp_path):
    settings = _settings(tmp_path)
    request = httpx.Request("POST", "https://example.test/v1")
    error = httpx.HTTPStatusError(
        "boom", request=request, response=httpx.Response(502, request=request, text="<html>bad gateway</html>")
    )
    report = await live.run_live_eval(settings, RaisingStub(error))
    assert "HTTP 502" in report["reason"]
    assert "html" not in report["reason"]


@pytest.mark.anyio
@pytest.mark.parametrize("payload", [None, [1, 2], "plain string", {"error": "text"}])
async def test_http_error_with_unexpected_json_shape_keeps_status_only(tmp_path, payload):
    settings = _settings(tmp_path)
    request = httpx.Request("POST", "https://example.test/v1")
    error = httpx.HTTPStatusError(
        "boom", request=request, response=httpx.Response(400, request=request, json=payload)
    )
    report = await live.run_live_eval(settings, RaisingStub(error))
    assert report["status"] == "provider_error"
    assert "HTTP 400" in report["reason"]


@pytest.mark.anyio
async def test_error_marker_keeps_redacted_provider_detail(tmp_path):
    settings = _settings(tmp_path)
    text = ('[Gemini API Error 400]: {"error": {"status": "FAILED_PRECONDITION", '
            '"message": "billing not enabled for key AIzaSyA1234567890abcdefghij at '
            'https://generativelanguage.googleapis.com/v1?key=SECRET"}}')
    report = await live.run_live_eval(settings, FixedTextStub(text))
    assert report["status"] == "provider_error"
    assert "FAILED_PRECONDITION" in report["reason"]
    assert "billing not enabled" in report["reason"]
    dumped = json.dumps(report)
    assert "AIzaSy" not in dumped and "SECRET" not in dumped


def test_cli_returns_nonzero_when_live_run_fails(tmp_path, monkeypatch):
    monkeypatch.setitem(
        live.PROVIDER_CLASSES, "claude", lambda **_: FixedTextStub("Completely unrelated text.")
    )
    out, md = tmp_path / "r.json", tmp_path / "r.md"
    code = live.main(["--output-json", str(out), "--output-markdown", str(md)],
                     env={"ANTHROPIC_API_KEY": "test-key"})
    assert code == 1
    assert json.loads(out.read_text())["status"] == "failed"
    assert "FAILED" in md.read_text()


@pytest.mark.anyio
async def test_unparseable_provider_response_is_a_provider_error(tmp_path):
    # e.g. ClaudeProvider reading content[0]["text"] when the first block is not text.
    report = await live.run_live_eval(_settings(tmp_path), RaisingStub(KeyError("text")))
    assert report["status"] == "provider_error"
    assert "Unexpected response shape" in report["reason"]


@pytest.mark.anyio
async def test_uncapped_long_response_stops_run_after_one_overshoot(tmp_path):
    # Reservation assumes <= 10 output tokens, but the provider returns far more
    # (as an uncapped Gemini/OpenAI response could). The run must stop at once.
    settings = _settings(tmp_path, max_output_tokens=10, budget_usd=0.001)
    stub = FixedTextStub("word " * 20000)
    report = await live.run_live_eval(settings, stub)
    assert report["status"] == "budget_exhausted"
    assert report["usage"]["model_calls"] == 1
    assert report["not_run_cases"]
