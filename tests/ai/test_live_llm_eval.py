"""Hermetic tests for the opt-in live-LLM evaluation (ai-engine/run_live_llm_eval.py).

No test calls a real model: providers are stubs or httpx mock transports.
"""

import json

import httpx
import pytest

import run_live_llm_eval as live
from app.core.ai_provider import AIProvider, AIResponse, MockAIProvider
from rag_dataset import get_evaluation_dataset
from tests.helpers.live_llm_eval import _no_real_embedding_calls  # noqa: F401  (autouse fixture: offline embeddings)


def _config(tmp_path, **overrides):
    config = json.loads(live.DEFAULT_CONFIG.read_text())
    # Hermetic tests must not wait for real rate-limit pacing.
    config.update(min_seconds_between_calls={}, rate_limit_wait_seconds=0)
    # The LLM judge adds calls; tests that count calls opt in explicitly.
    config.update(judge={"enabled": False})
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


def test_repository_config_defaults_to_gemini_free_tier():
    settings = live.load_settings(live.DEFAULT_CONFIG, {})
    assert settings.provider == "gemini"
    assert settings.provider_env_var == "GEMINI_API_KEY"
    # gemini-2.5 models return 404 for new keys, so the default must not be one.
    assert not settings.model.startswith("gemini-2.")
    # Free tiers cap requests per minute: the default run must be paced and retry 429s.
    assert settings.min_seconds_between_calls >= 4
    assert settings.rate_limit_retries >= 1 and settings.rate_limit_wait_seconds > 0
    # Google recommends temperature 1.0 for Gemini 3 models.
    assert settings.temperature == 1.0


def test_missing_gemini_key_skips_with_clear_message(tmp_path, monkeypatch):
    def fail(*_args, **_kwargs):
        raise AssertionError("no provider may be constructed without a key")

    monkeypatch.setitem(live.PROVIDER_CLASSES, "gemini", fail)
    out, md = tmp_path / "report.json", tmp_path / "report.md"
    code = live.main(["--output-json", str(out), "--output-markdown", str(md)], env={"ANTHROPIC_API_KEY": "unused"})
    report = json.loads(out.read_text())
    assert code == 0
    assert report["status"] == "skipped" and report["provider"] == "gemini"
    assert "GEMINI_API_KEY is not set" in report["reason"] and "not a pass" in report["reason"]
    assert "SKIPPED" in md.read_text()


@pytest.mark.parametrize(
    "override",
    [
        {"min_seconds_between_calls": {"gemini": -1}},
        {"rate_limit_retries": 99},
        {"rate_limit_wait_seconds": "soon"},
        {"min_seconds_between_calls": ["gemini"]},
        {"rate_limit_retries": True},
        {"rate_limit_retries": 2.7},
        {"temperature": {"gemini": 5}},
    ],
)
def test_invalid_rate_limit_settings_are_refused(tmp_path, override):
    with pytest.raises(live.ConfigError):
        _settings(tmp_path, **override)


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
    code = live.main(
        ["--config", str(_config(tmp_path))], env={"LIVE_LLM_EVAL_MODEL": "unpriced-model", "ANTHROPIC_API_KEY": "x"}
    )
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
        pricing_usd_per_million_tokens={"gemini-3.1-flash-lite": {"input": 10.0, "output": 50.0}},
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
    report = await live.run_live_eval(settings, FixedTextStub("[Gemini API Error 429]: quota exhausted"))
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
    body = {"type": "error", "error": {"type": "invalid_request_error", "message": "Your credit balance is too low."}}
    error = httpx.HTTPStatusError("boom", request=request, response=httpx.Response(400, request=request, json=body))
    report = await live.run_live_eval(settings, RaisingStub(error))
    assert report["status"] == "provider_error"
    assert "HTTP 400" in report["reason"]
    assert "invalid_request_error: Your credit balance is too low." in report["reason"]
    assert "SECRET-KEY" not in json.dumps(report)


@pytest.mark.anyio
async def test_http_error_detail_redacts_keys_and_is_bounded(tmp_path):
    settings = _settings(tmp_path)
    request = httpx.Request("POST", "https://example.test/v1")
    body = {"error": {"status": "INVALID_ARGUMENT", "message": "bad key sk-ant-api03-abcdefghijklmnop " + "x" * 500}}
    error = httpx.HTTPStatusError("boom", request=request, response=httpx.Response(400, request=request, json=body))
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
    error = httpx.HTTPStatusError("boom", request=request, response=httpx.Response(400, request=request, json=payload))
    report = await live.run_live_eval(settings, RaisingStub(error))
    assert report["status"] == "provider_error"
    assert "HTTP 400" in report["reason"]


@pytest.mark.anyio
async def test_error_marker_keeps_redacted_provider_detail(tmp_path):
    settings = _settings(tmp_path)
    text = (
        '[Gemini API Error 400]: {"error": {"status": "FAILED_PRECONDITION", '
        '"message": "billing not enabled for key AIzaSyA1234567890abcdefghij at '
        'https://generativelanguage.googleapis.com/v1?key=SECRET"}}'
    )
    report = await live.run_live_eval(settings, FixedTextStub(text))
    assert report["status"] == "provider_error"
    assert "FAILED_PRECONDITION" in report["reason"]
    assert "billing not enabled" in report["reason"]
    dumped = json.dumps(report)
    assert "AIzaSy" not in dumped and "SECRET" not in dumped


def test_cli_returns_nonzero_when_live_run_fails(tmp_path, monkeypatch):
    monkeypatch.setitem(live.PROVIDER_CLASSES, "gemini", lambda **_: FixedTextStub("Completely unrelated text."))
    out, md = tmp_path / "r.json", tmp_path / "r.md"
    code = live.main(
        ["--config", str(_config(tmp_path)), "--output-json", str(out), "--output-markdown", str(md)],
        env={"GEMINI_API_KEY": "test-key"},
    )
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


class SequenceStub(AIProvider):
    """Returns (or raises) the given outcomes in order, then answers normally."""

    def __init__(self, outcomes):
        self.outcomes = list(outcomes)
        self.delegate = MockAIProvider(model_name="stub")
        self.calls = 0

    async def generate(self, prompt, system=None, temperature=0.0):
        self.calls += 1
        if self.outcomes:
            outcome = self.outcomes.pop(0)
            if isinstance(outcome, Exception):
                raise outcome
            return AIResponse(text=outcome, model="stub", provider="stub")
        return await self.delegate.generate(prompt, system=system, temperature=temperature)


class FakeClock:
    def __init__(self):
        self.now = 0.0
        self.sleeps = []

    def time(self):
        return self.now

    async def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.now += seconds


def _budgeted(settings, inner, clock):
    return live.BudgetedProvider(inner=inner, settings=settings, sleep=clock.sleep, clock=clock.time)


def _http_429():
    request = httpx.Request("POST", "https://example.test/v1")
    return httpx.HTTPStatusError("rate limited", request=request, response=httpx.Response(429, request=request))


@pytest.mark.anyio
async def test_calls_are_paced_to_the_configured_interval(tmp_path):
    settings = _settings(tmp_path, min_seconds_between_calls={"gemini": 5})
    clock = FakeClock()
    budgeted = _budgeted(settings, SequenceStub([]), clock)
    for _ in range(3):
        await budgeted.generate("question")
        clock.now += 1  # the caller spends 1 s between calls
    assert clock.sleeps == [4, 4]


@pytest.mark.anyio
async def test_gemini_429_error_text_is_retried_then_succeeds(tmp_path):
    settings = _settings(tmp_path, rate_limit_retries=2, rate_limit_wait_seconds=30)
    clock = FakeClock()
    stub = SequenceStub(["[Gemini API Error 429]: RESOURCE_EXHAUSTED"])
    budgeted = _budgeted(settings, stub, clock)
    response = await budgeted.generate("question")
    assert not response.text.startswith("[Gemini")
    assert stub.calls == 2 and clock.sleeps == [30]
    assert budgeted.rate_limit_retries_used == 1
    assert len(budgeted.calls) == 1, "a rate-limited attempt is not a recorded call"


@pytest.mark.anyio
async def test_http_429_is_retried(tmp_path):
    settings = _settings(tmp_path, rate_limit_retries=1, rate_limit_wait_seconds=10)
    clock = FakeClock()
    stub = SequenceStub([_http_429()])
    budgeted = _budgeted(settings, stub, clock)
    await budgeted.generate("question")
    assert stub.calls == 2 and clock.sleeps == [10]


@pytest.mark.anyio
async def test_persistent_429_ends_run_as_provider_error(tmp_path):
    settings = _settings(tmp_path, rate_limit_retries=2)
    stub = SequenceStub(["[Gemini API Error 429]: quota"] * 10)
    report = await live.run_live_eval(settings, stub)
    assert report["status"] == "provider_error"
    assert "429" in report["reason"]
    assert stub.calls == 3, "one call plus two retries"
    assert report["usage"]["rate_limit_retries"] == 2


@pytest.mark.anyio
async def test_non_rate_limit_errors_are_not_retried(tmp_path):
    settings = _settings(tmp_path, rate_limit_retries=2)
    stub = SequenceStub(["[Gemini API Error 400]: bad request"])
    report = await live.run_live_eval(settings, stub)
    assert report["status"] == "provider_error"
    assert stub.calls == 1


@pytest.mark.anyio
async def test_http_429_on_last_attempt_is_a_provider_error(tmp_path):
    settings = _settings(tmp_path, rate_limit_retries=1)
    stub = SequenceStub([_http_429(), _http_429()])
    report = await live.run_live_eval(settings, stub)
    assert report["status"] == "provider_error"
    assert "HTTP 429 from gemini" in report["reason"]
    assert stub.calls == 2


@pytest.mark.anyio
async def test_zero_retries_means_no_retry(tmp_path):
    settings = _settings(tmp_path, rate_limit_retries=0)
    stub = SequenceStub(["[Gemini API Error 429]: quota"])
    report = await live.run_live_eval(settings, stub)
    assert report["status"] == "provider_error"
    assert stub.calls == 1


@pytest.mark.anyio
async def test_gemini_503_overloaded_is_retried(tmp_path):
    settings = _settings(tmp_path, rate_limit_retries=1, rate_limit_wait_seconds=7)
    clock = FakeClock()
    stub = SequenceStub(["[Gemini API Error 503]: UNAVAILABLE model overloaded"])
    budgeted = _budgeted(settings, stub, clock)
    await budgeted.generate("question")
    assert stub.calls == 2 and clock.sleeps == [7]


class TemperatureSpy(AIProvider):
    def __init__(self):
        self.temperatures = []

    async def generate(self, prompt, system=None, temperature=0.0):
        self.temperatures.append(temperature)
        return AIResponse(text="answer", model="stub", provider="stub")


@pytest.mark.anyio
async def test_configured_temperature_overrides_caller(tmp_path):
    spy = TemperatureSpy()
    budgeted = live.BudgetedProvider(inner=spy, settings=_settings(tmp_path))
    await budgeted.generate("question", temperature=0.0)
    assert spy.temperatures == [1.0]

    spy = TemperatureSpy()
    claude = _settings(tmp_path, env={"LIVE_LLM_EVAL_PROVIDER": "claude"}, temperature={"gemini": 1.0})
    await live.BudgetedProvider(inner=spy, settings=claude).generate("question", temperature=0.3)
    assert spy.temperatures == [0.3], "providers without an override keep the caller's temperature"


@pytest.mark.anyio
async def test_failed_cases_report_which_check_failed_without_the_answer(tmp_path):
    secret_answer = "Passengers receive a free unicorn upgrade on Mars routes."
    report = await live.run_live_eval(_settings(tmp_path), FixedTextStub(secret_answer))
    failed = [c for c in report["cases"] if not c["passed"]]
    assert failed
    for case in failed:
        assert case["failed_checks"], case["id"]
        assert "min_groundedness" in case["failed_checks"]
        assert "unicorn" in case["unsupported_terms"]
    markdown = live.render_markdown(report)
    assert "missing keywords:" in markdown
    assert "groundedness" in markdown and "terms not in context: " in markdown
    assert secret_answer not in json.dumps(report) and secret_answer not in markdown


def test_failure_reason_lists_keywords_groundedness_and_other_checks():
    case = {
        "id": "RAG-X",
        "failed_checks": ["required_keyword:fup", "min_groundedness", "expected_citation"],
        "scores": {"groundedness": 0.72},
        "min_groundedness": 0.8,
        "unsupported_terms": ["throttled"],
    }
    assert live._failure_reason(case) == (
        "RAG-X: missing keywords: fup; groundedness 0.72 < 0.8 "
        "(terms not in context: throttled); failed: expected_citation"
    )


@pytest.mark.anyio
async def test_summary_lists_retrieval_per_case_without_answers(tmp_path):
    """W22 LE1: the job summary shows each case's top similarity and refusal, never the answer."""
    secret_answer = "Passengers receive a free unicorn upgrade on Mars routes."
    report = await live.run_live_eval(_settings(tmp_path), FixedTextStub(secret_answer))
    markdown = live.render_markdown(report)
    assert "Retrieval per case (gated embedder `mock_hashed_terms`, floor 0.25):" in markdown
    for case in report["cases"]:
        assert isinstance(case["expected_refusal"], bool) and isinstance(case["refused"], bool)
        assert f"| {case['id']} | {case['domain']} |" in markdown
    refusal = next(c for c in report["cases"] if c["id"] == "RAG-UNSUP-01")
    assert refusal["expected_refusal"] and refusal["refused"]
    assert secret_answer not in markdown


def test_failure_reason_names_missing_reference_facts_labels_only():
    case = {"id": "RAG-X", "failed_checks": ["required_keyword:hipaa"], "missing_facts": ["18"]}
    assert live._failure_reason(case) == "RAG-X: missing keywords: hipaa; reference facts not stated: 18"


def test_retrieval_table_handles_old_reports_without_the_fields():
    report = {"metadata": {}, "cases": [{"id": "RAG-OLD", "passed": True, "scores": {}}]}
    assert "| RAG-OLD |  | n/a | n/a | n/a | n/a | yes |" in live.render_retrieval_table(report)


def _gemini_answering(*usages):
    """A live Gemini provider whose answers carry the given usageMetadata values, in order."""
    queue = list(usages)

    def answer(_request):
        candidate = {"content": {"parts": [{"text": "x" * 30}]}, "finishReason": "STOP"}
        return httpx.Response(200, json={"candidates": [candidate], "usageMetadata": queue.pop(0)})

    return live.LiveGeminiProvider(api_key="test-key", model="m", transport=httpx.MockTransport(answer))


@pytest.mark.anyio
async def test_gemini_thinking_tokens_are_recorded_as_output(tmp_path):
    settings = _settings(tmp_path)
    provider = _gemini_answering(
        {"candidatesTokenCount": 10, "thoughtsTokenCount": 500},
        {"candidatesTokenCount": 10},
        {"thoughtsTokenCount": "many"},
        None,
    )
    budgeted = live.BudgetedProvider(inner=provider, settings=settings)
    for _ in range(4):
        await budgeted.generate("question")

    text_only = budgeted.estimate_tokens("x" * 30)
    # An answer without a thinking count adds nothing, and never keeps the count of the answer before it.
    assert [call["output_tokens_est"] for call in budgeted.calls] == [text_only + 500, text_only, text_only, text_only]
    prompt_tokens = budgeted.calls[0]["input_tokens_est"]
    assert budgeted.spent_usd == pytest.approx(budgeted.cost(prompt_tokens * 4, text_only * 4 + 500))


@pytest.mark.anyio
async def test_thinking_tokens_count_towards_the_budget(tmp_path):
    settings = _settings(tmp_path, max_output_tokens=10, budget_usd=0.001)
    budgeted = live.BudgetedProvider(inner=_gemini_answering({"thoughtsTokenCount": 4000}), settings=settings)
    with pytest.raises(live.BudgetExhausted, match="Last response took spend"):
        await budgeted.generate("question")
