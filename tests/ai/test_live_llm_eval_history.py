"""Determinism, model version, prompt-set hash, per-category thresholds and score
history for the nightly live LLM evaluation (ai-engine/run_live_llm_eval.py, gap S13).

Hermetic: providers are stubs or httpx mock transports; no real model, no real key.
"""

import json

import httpx
import pytest

import run_live_llm_eval as live
from app.core.ai_provider import AIProvider, AIResponse, GeminiProvider, MockAIProvider, OpenAIProvider
from rag_dataset import get_evaluation_dataset


def _no_network(request: httpx.Request) -> httpx.Response:
    return httpx.Response(403, json={"error": {"status": "PERMISSION_DENIED", "message": "network disabled in tests"}})


@pytest.fixture(autouse=True)
def _no_real_embedding_calls(monkeypatch):
    """main() builds real Gemini embeddings when GEMINI_API_KEY is set; keep every test offline.

    Each embedding call is refused (HTTP 403, not retried) and the run falls back to the
    mock embedder. The real path is tested in test_live_llm_eval_embeddings.py.
    """
    monkeypatch.setattr(live, "EMBEDDING_HTTP_TRANSPORT", httpx.MockTransport(_no_network))


FAKE_KEY = "test-key-not-a-secret"


def _config(tmp_path, **overrides):
    config = json.loads(live.DEFAULT_CONFIG.read_text())
    config.update(min_seconds_between_calls={}, rate_limit_wait_seconds=0, judge={"enabled": False})
    config.update(overrides)
    path = tmp_path / "live.json"
    path.write_text(json.dumps(config))
    return path


def _settings(tmp_path, env=None, **overrides):
    return live.load_settings(_config(tmp_path, **overrides), env or {})


class Grounded(AIProvider):
    def __init__(self):
        self.delegate = MockAIProvider(model_name="stub")

    async def generate(self, prompt, system=None, temperature=0.0):
        return await self.delegate.generate(prompt, system=system, temperature=temperature)


class Fixed(AIProvider):
    def __init__(self, text):
        self.text = text

    async def generate(self, prompt, system=None, temperature=0.0):
        return AIResponse(text=self.text, model="stub", provider="stub")


# --- determinism settings and the provider seed ----------------------------------------------


def test_repository_config_is_seeded_and_keeps_gemini_3_at_temperature_one():
    gemini = live.load_settings(live.DEFAULT_CONFIG, {})
    assert gemini.seed is not None and gemini.seed_sent
    assert gemini.temperature == 1.0  # Google advises against < 1.0 for Gemini 3
    for provider in ("claude", "openai"):
        settings = live.load_settings(live.DEFAULT_CONFIG, {"LIVE_LLM_EVAL_PROVIDER": provider})
        assert settings.temperature == 0.0
    claude = live.load_settings(live.DEFAULT_CONFIG, {"LIVE_LLM_EVAL_PROVIDER": "claude"})
    assert not claude.seed_sent, "the Anthropic API takes no seed"


@pytest.mark.parametrize("seed", [-1, 2**31, 1.5, "7", True])
def test_invalid_seed_is_refused(tmp_path, seed):
    with pytest.raises(live.ConfigError, match="seed"):
        _settings(tmp_path, seed=seed)


def test_null_seed_sends_no_seed(tmp_path):
    settings = _settings(tmp_path, seed=None)
    assert settings.seed is None and not settings.seed_sent


def _recording_transport(seen, body):
    def handler(request):
        seen.append(json.loads(request.content))
        return httpx.Response(200, json=body)

    return httpx.MockTransport(handler)


@pytest.mark.anyio
async def test_gemini_seed_goes_in_generation_config_only_when_set():
    body = {"candidates": [{"content": {"parts": [{"text": "ok"}]}}], "modelVersion": "gemini-x-001"}
    seen = []
    await GeminiProvider(api_key=FAKE_KEY, model="m", transport=_recording_transport(seen, body)).generate("q")
    await GeminiProvider(api_key=FAKE_KEY, model="m", seed=11, transport=_recording_transport(seen, body)).generate(
        "q", temperature=1.0
    )
    assert seen[0]["generationConfig"] == {"temperature": 0.0}, "default keeps the old payload"
    assert seen[1]["generationConfig"] == {"temperature": 1.0, "seed": 11}


@pytest.mark.anyio
async def test_openai_seed_is_sent_only_when_set():
    body = {"model": "gpt-4o-mini-2024-07-18", "choices": [{"message": {"content": "ok"}}]}
    seen = []
    await OpenAIProvider(api_key=FAKE_KEY, transport=_recording_transport(seen, body)).generate("q")
    await OpenAIProvider(api_key=FAKE_KEY, seed=5, transport=_recording_transport(seen, body)).generate("q")
    assert "seed" not in seen[0]
    assert seen[1]["seed"] == 5


@pytest.mark.anyio
@pytest.mark.parametrize(
    "provider, body, expected",
    [
        (
            "gemini",
            {"candidates": [{"content": {"parts": [{"text": "ok"}]}}], "modelVersion": "gemini-3.1-flash-lite-001"},
            "gemini-3.1-flash-lite-001",
        ),
        (
            "openai",
            {"model": "gpt-4o-mini-2024-07-18", "choices": [{"message": {"content": "ok"}}]},
            "gpt-4o-mini-2024-07-18",
        ),
        ("claude", {"model": "claude-haiku-4-5-20251001", "content": [{"text": "ok"}]}, "claude-haiku-4-5-20251001"),
    ],
)
async def test_live_providers_record_the_model_version_the_api_reports(provider, body, expected):
    seen = []
    live_provider = live.PROVIDER_CLASSES[provider](
        api_key=FAKE_KEY, model="configured-alias", transport=_recording_transport(seen, body)
    )
    response = await live_provider.generate("q")
    assert response.text == "ok"
    assert live_provider.reported_model_version == expected


@pytest.mark.anyio
async def test_reported_model_version_is_redacted_and_bounded():
    body = {
        "candidates": [{"content": {"parts": [{"text": "ok"}]}}],
        "modelVersion": "m AIzaSyA1234567890abcdefghij " + "x" * 300,
    }
    provider = live.PROVIDER_CLASSES["gemini"](api_key=FAKE_KEY, model="m", transport=_recording_transport([], body))
    await provider.generate("q")
    assert "AIzaSy" not in provider.reported_model_version
    assert len(provider.reported_model_version) <= 100


def test_cli_passes_seed_only_to_providers_that_take_one(tmp_path, monkeypatch):
    built = {}

    def factory(name):
        def build(**kwargs):
            built[name] = kwargs
            return Grounded()

        return build

    for name in ("gemini", "claude"):
        monkeypatch.setitem(live.PROVIDER_CLASSES, name, factory(name))
    out = tmp_path / "r.json"
    assert (
        live.main(["--config", str(_config(tmp_path)), "--output-json", str(out)], env={"GEMINI_API_KEY": FAKE_KEY})
        == 0
    )
    assert (
        live.main(
            ["--config", str(_config(tmp_path)), "--output-json", str(out)],
            env={"LIVE_LLM_EVAL_PROVIDER": "claude", "ANTHROPIC_API_KEY": FAKE_KEY},
        )
        == 0
    )
    assert built["gemini"]["seed"] == 1729
    assert "seed" not in built["claude"]


# --- report metadata: sampling, model version, prompt-set hash -------------------------------


@pytest.mark.anyio
async def test_report_records_sampling_version_and_prompt_set_hash(tmp_path):
    report = await live.run_live_eval(_settings(tmp_path), Grounded())
    meta = report["metadata"]
    assert meta["sampling"] == {"temperature": 1.0, "seed": 1729, "seed_supported": True}
    assert meta["model_version_reported"] == live.NOT_REPORTED
    assert meta["prompt_set_hash"] == live.prompt_set_hash(get_evaluation_dataset())
    assert meta["prompt_set_hash"].startswith("sha256:") and len(meta["prompt_set_hash"]) == 71
    markdown = live.render_markdown(report)
    assert "Sampling: temperature 1.0, seed 1729" in markdown and "reported version" in markdown


def test_prompt_set_hash_is_stable_and_changes_with_the_dataset():
    cases = get_evaluation_dataset()
    assert live.prompt_set_hash(cases) == live.prompt_set_hash(list(cases))
    assert live.prompt_set_hash(cases[:-1]) != live.prompt_set_hash(cases)


@pytest.mark.anyio
async def test_skipped_report_still_records_sampling(tmp_path):
    out = tmp_path / "r.json"
    assert live.main(["--config", str(_config(tmp_path)), "--output-json", str(out)], env={}) == 0
    report = json.loads(out.read_text())
    assert report["status"] == "skipped"
    assert report["metadata"]["sampling"]["seed"] == 1729


# --- per-category thresholds -----------------------------------------------------------------


def test_repository_config_gates_multi_case_domains():
    settings = live.load_settings(live.DEFAULT_CONFIG, {})
    domains = settings.category_thresholds["domain"]
    assert set(domains) >= {"airline", "fintech", "healthcare", "unsupported"}
    assert all(0 < limit <= 1 for limit in domains.values())


@pytest.mark.parametrize(
    "category_thresholds, match",
    [
        ({"domain": {"mars": 0.5}}, "not in the dataset"),
        ({"region": {"airline": 0.5}}, "Unknown category group"),
        ({"domain": {"airline": 1.5}}, "from 0 to 1"),
        ({"domain": {"airline": True}}, "from 0 to 1"),
        ({"domain": ["airline"]}, "must map"),
        ("airline", "must map"),
    ],
)
def test_invalid_category_thresholds_are_refused(tmp_path, category_thresholds, match):
    with pytest.raises(live.ConfigError, match=match):
        _settings(tmp_path, category_thresholds=category_thresholds)


@pytest.mark.anyio
async def test_grounded_model_passes_every_category(tmp_path):
    report = await live.run_live_eval(_settings(tmp_path), Grounded())
    assert report["status"] == "passed", report["reason"]
    domains = report["categories"]["domain"]
    assert sum(c["cases"] for c in domains.values()) == report["total_cases"]
    assert set(report["categories"]["dimension"]) == {c.dimension for c in get_evaluation_dataset()}
    assert report["thresholds"]["domain:airline"] == {"threshold": 0.7, "actual": 1.0, "passed": True}
    assert domains["telecom"]["threshold"] is None, "single-case domains are reported, not gated"
    assert "Domains without a threshold (reported only)" in live.render_markdown(report)


class FailsDomain(AIProvider):
    """Grounded answers except for questions about one topic."""

    def __init__(self, marker):
        self.marker = marker
        self.delegate = MockAIProvider(model_name="stub")

    async def generate(self, prompt, system=None, temperature=0.0):
        question = prompt.split("Question:", 1)[-1].lower()
        if self.marker in question:
            return AIResponse(text="Passengers receive a free unicorn upgrade.", model="stub", provider="stub")
        return await self.delegate.generate(prompt, system=system, temperature=temperature)


@pytest.mark.anyio
async def test_failing_category_fails_the_run_with_a_clear_message(tmp_path):
    # Overall gates are loose so only the category threshold can fail the run.
    settings = _settings(
        tmp_path,
        thresholds={
            "min_case_pass_rate": 0.5,
            "groundedness": 0.1,
            "context_relevance": 0.1,
            "citation_accuracy": 0.1,
            "truthful_refusal": 0.1,
        },
        category_thresholds={"domain": {"healthcare": 1.0, "airline": 0.5}},
    )
    report = await live.run_live_eval(settings, FailsDomain("hipaa"))
    assert report["status"] == "failed"
    healthcare = report["categories"]["domain"]["healthcare"]
    assert healthcare["failed_case_ids"] == ["RAG-STD-02"]
    assert report["reason"] == (
        "Thresholds not met: domain 'healthcare' case pass rate 0.5 < 1.0 (1/2 passed; failed: RAG-STD-02)"
    )
    assert "| domain:healthcare | 1.0 | 0.5 | FAIL |" in live.render_markdown(report)


@pytest.mark.anyio
async def test_metric_failure_message_names_actual_and_limit(tmp_path):
    report = await live.run_live_eval(_settings(tmp_path), Fixed("Passengers receive a free unicorn upgrade."))
    assert report["status"] == "failed"
    assert "groundedness " in report["reason"] and " < 0.6" in report["reason"]


@pytest.mark.anyio
async def test_cases_not_run_count_against_their_category(tmp_path):
    settings = _settings(tmp_path, max_cases=3)
    report = await live.run_live_eval(settings, Grounded())
    assert sum(c["cases"] for c in report["categories"]["domain"].values()) == 3


# --- history and trend -----------------------------------------------------------------------


def _report(status="passed", run_id="1", case_rate=0.9, groundedness=0.8, cost=0.01, prompt_hash="sha256:a"):
    return {
        "status": status,
        "provider": "gemini",
        "model": "gemini-3.1-flash-lite",
        "reason": f"provider said {FAKE_KEY}",
        "metadata": {
            "run_id": run_id,
            "revision": "abc",
            "evaluated_at": f"2026-12-{int(run_id):02d}T03:43:00+00:00",
            "model_version_reported": "gemini-3.1-flash-lite-001",
            "prompt_set_hash": prompt_hash,
            "sampling": {"temperature": 1.0, "seed": 1729, "seed_supported": True},
        },
        "metrics": {"groundedness": groundedness, "context_relevance": 1.0},
        "thresholds": {"case_pass_rate": {"threshold": 0.8, "actual": case_rate, "passed": True}},
        "categories": {"domain": {"airline": {"pass_rate": 1.0}}},
        "usage": {"cost_usd_est": cost, "model_calls": 9},
        "cases": [{"id": "RAG-1", "answer": "secret answer text"}],
        "evaluated_cases": 15,
        "total_cases": 15,
    }


def test_first_run_starts_history_with_a_first_run_trend(tmp_path):
    path = tmp_path / "history" / "h.json"
    trend = live.record_history(path, _report(), max_runs=5)
    assert trend == {"previous_run_id": None, "note": "no history yet"}
    history = json.loads(path.read_text())
    assert history["schema_version"] == 1 and len(history["runs"]) == 1
    assert "nothing to compare yet" in live.render_trend(trend)


def test_trend_compares_with_previous_scored_run(tmp_path):
    path = tmp_path / "h.json"
    live.record_history(path, _report(run_id="1", case_rate=0.8, groundedness=0.7, cost=0.01), 5)
    live.record_history(path, _report(status="provider_error", run_id="2"), 5)
    trend = live.record_history(path, _report(run_id="3", case_rate=0.9, groundedness=0.75, cost=0.012), 5)
    assert trend["previous_run_id"] == "1", "error runs are kept but not compared against"
    assert trend["comparable"] is True
    assert trend["scores"]["case_pass_rate"] == {"actual": 0.9, "previous": 0.8, "delta": 0.1}
    assert trend["scores"]["groundedness"]["delta"] == 0.05
    line = live.render_trend(trend)
    assert line.startswith("Trend vs previous run 1 (2026-12-01T03:43:00+00:00): case_pass_rate 0.9 (+0.1)")
    assert "groundedness 0.75 (+0.05)" in line and "est. cost $0.0120 (previous $0.0100)" in line
    assert "not like-for-like" not in line


def test_trend_flags_a_changed_prompt_set(tmp_path):
    path = tmp_path / "h.json"
    live.record_history(path, _report(run_id="1"), 5)
    trend = live.record_history(path, _report(run_id="2", prompt_hash="sha256:b"), 5)
    assert trend["comparable"] is False
    assert "not like-for-like" in live.render_trend(trend)


def test_history_is_bounded_to_max_runs(tmp_path):
    path = tmp_path / "h.json"
    for run in range(1, 8):
        live.record_history(path, _report(run_id=str(run)), max_runs=3)
    runs = json.loads(path.read_text())["runs"]
    assert [r["run_id"] for r in runs] == ["5", "6", "7"]


def test_history_keeps_no_answers_reasons_or_keys(tmp_path):
    path = tmp_path / "h.json"
    live.record_history(path, _report(), 5)
    text = path.read_text()
    assert FAKE_KEY not in text and "secret answer text" not in text and "reason" not in text
    entry = json.loads(text)["runs"][0]
    assert entry["model_version_reported"] == "gemini-3.1-flash-lite-001"
    assert entry["prompt_set_hash"] == "sha256:a"
    assert entry["sampling"]["seed"] == 1729


@pytest.mark.parametrize("content", ["not json", "[]", '{"schema_version": 99, "runs": []}', '{"runs": "x"}'])
def test_unreadable_history_starts_fresh_and_says_so(tmp_path, content):
    path = tmp_path / "h.json"
    path.write_text(content)
    trend = live.record_history(path, _report(), 5)
    assert trend["previous_run_id"] is None
    assert "started a new history" in trend["note"]
    assert len(json.loads(path.read_text())["runs"]) == 1


@pytest.mark.parametrize("value", [0, 366, True, "30"])
def test_invalid_history_max_runs_is_refused(tmp_path, value):
    with pytest.raises(live.ConfigError, match="history_max_runs"):
        _settings(tmp_path, history_max_runs=value)


def test_cli_writes_history_and_trend_to_report_and_summary(tmp_path, monkeypatch):
    monkeypatch.setitem(live.PROVIDER_CLASSES, "gemini", lambda **_: Grounded())
    history, out, md = tmp_path / "h.json", tmp_path / "r.json", tmp_path / "r.md"
    args = [
        "--config",
        str(_config(tmp_path)),
        "--output-json",
        str(out),
        "--output-markdown",
        str(md),
        "--history",
        str(history),
    ]
    env = {"GEMINI_API_KEY": FAKE_KEY}
    monkeypatch.setenv("GITHUB_RUN_ID", "100")
    assert live.main(args, env=env) == 0
    monkeypatch.setenv("GITHUB_RUN_ID", "101")
    assert live.main(args, env=env) == 0
    report = json.loads(out.read_text())
    assert report["trend"]["previous_run_id"] == "100"
    assert report["trend"]["comparable"] is True
    assert report["trend"]["scores"]["case_pass_rate"]["delta"] == 0.0
    assert "Trend vs previous run" in md.read_text()
    assert len(json.loads(history.read_text())["runs"]) == 2
    assert FAKE_KEY not in history.read_text() and FAKE_KEY not in out.read_text()


def test_skipped_run_does_not_touch_history(tmp_path):
    history = tmp_path / "h.json"
    assert (
        live.main(
            ["--config", str(_config(tmp_path)), "--output-json", str(tmp_path / "r.json"), "--history", str(history)],
            env={},
        )
        == 0
    )
    assert not history.exists()


def test_nightly_workflow_carries_history_in_cache_and_artifact():
    workflow = (live.ROOT / ".github" / "workflows" / "nightly-llm-eval.yml").read_text()
    history = "llm-eval-history/live-llm-eval-history.json"
    assert f"--history {history}" in workflow
    assert "actions/cache/restore@" in workflow and "actions/cache/save@" in workflow
    assert workflow.count(f"path: {history}") == 2, "restore and save must use the same path"
    assert "restore-keys: live-llm-eval-history-" in workflow
    assert f"cp {history} llm-eval-results/" in workflow, "history must also land in the evidence artifact"
    assert "git push" not in workflow and "contents: write" not in workflow
