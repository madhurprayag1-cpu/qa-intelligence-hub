"""Real-embedding path of the nightly live LLM evaluation (gap review M12).

Hermetic: a fake Gemini batchEmbedContents API (httpx.MockTransport) answers with the
hashed-term mock vectors, so retrieval with "real" embeddings behaves like the mock
path and the tests can check what changes: calls, batching, fallbacks and the report.
No network, no real key, no real model.
"""

import json

import httpx
import pytest

import embedding_eval
import run_live_llm_eval as live
from app.core.ai_provider import AIProvider, AIResponse, GeminiEmbeddingProvider, MockAIProvider, MockEmbeddingProvider
from embedding_eval import (
    MOCK_EMBEDDING_NAME,
    REAL_RETRIEVAL_MIN_SCORE,
    TASK_DOCUMENT,
    TASK_FACT,
    TASK_QUERY,
    TASK_SIMILARITY,
)
from evaluation import cosine_similarity, embedding_claims, embedding_groundedness, reference_similarity
from rag_dataset import get_evaluation_dataset
from run_rag_benchmark import RETRIEVAL_MIN_SCORE

FAKE_KEY = "test-key-not-a-secret"
MOCK = MockEmbeddingProvider()


def _config(tmp_path, **overrides):
    config = json.loads(live.DEFAULT_CONFIG.read_text())
    config.update(min_seconds_between_calls={}, rate_limit_wait_seconds=0, judge={"enabled": False})
    config.update(overrides)
    path = tmp_path / "live.json"
    path.write_text(json.dumps(config))
    return path


def _settings(tmp_path, **overrides):
    return live.load_settings(_config(tmp_path, **overrides), {})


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


class FakeEmbeddingAPI:
    """batchEmbedContents stand-in: mock vectors, a queue of failure statuses, a request log."""

    def __init__(self, failures=None, timeout_on=None):
        self.failures = dict(failures or {})  # call number (1-based) -> HTTP status
        self.timeout_on = set(timeout_on or ())
        self.calls = 0
        self.requests = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.calls += 1
        if self.calls in self.timeout_on:
            raise httpx.ReadTimeout("timed out", request=request)
        status = self.failures.get(self.calls)
        if status:
            return httpx.Response(status, json={"error": {"code": status, "message": "quota exceeded"}})
        body = json.loads(request.content)
        self.requests.append(body["requests"])
        texts = [r["content"]["parts"][0]["text"] for r in body["requests"]]
        return httpx.Response(200, json={"embeddings": [{"values": v} for v in MOCK.embed(texts)]})

    def sent(self, task_type):
        return [
            r["content"]["parts"][0]["text"] for batch in self.requests for r in batch if r["taskType"] == task_type
        ]


def _embedder(api, **kwargs):
    kwargs.setdefault("sleep", lambda _s: None)
    return GeminiEmbeddingProvider(api_key=FAKE_KEY, transport=httpx.MockTransport(api), **kwargs)


async def _run(tmp_path, api, provider=None, gate="real", **kwargs):
    """Run with the fake real embedder; ``gate`` is gated_retrieval_embedder ("real" or "mock")."""
    kwargs.setdefault("embedding_min_score", RETRIEVAL_MIN_SCORE)  # the fake returns mock vectors
    return await live.run_live_eval(
        _settings(tmp_path, gated_retrieval_embedder=gate),
        provider or Grounded(),
        embedding_provider=_embedder(api),
        **kwargs,
    )


# --- success: real embeddings for retrieval and metrics ----------------------------------------


@pytest.mark.anyio
async def test_real_embeddings_are_used_and_recorded(tmp_path):
    api = FakeEmbeddingAPI()
    report = await _run(tmp_path, api)

    meta = report["metadata"]
    assert meta["embedding_provider"] == "gemini:gemini-embedding-001"
    assert meta["embedding_metrics_provider"] == "gemini:gemini-embedding-001"
    assert meta["embedding_fallback_reason"] is None and meta["embedding_fallback_stage"] is None
    assert report["status"] == "passed"
    # One batched call up front (corpus, questions, references), one after the cases.
    assert report["usage"]["embedding_http_calls"] == api.calls == 2
    assert report["usage"]["embedding_texts"] == sum(len(batch) for batch in api.requests)
    assert FAKE_KEY not in json.dumps(report)


@pytest.mark.anyio
async def test_corpus_is_embedded_once_and_questions_with_the_query_task_type(tmp_path):
    api = FakeEmbeddingAPI()
    report = await _run(tmp_path, api)

    documents = api.sent(TASK_DOCUMENT)
    assert documents and len(documents) == len(set(documents)), "each corpus chunk embedded once"
    assert {r["taskType"] for r in api.requests[0]} == {TASK_DOCUMENT, TASK_QUERY, TASK_SIMILARITY}
    assert sorted(api.sent(TASK_QUERY)) == sorted(case.query for case in get_evaluation_dataset())
    # Answers and claims are embedded in the second call only.
    assert {r["taskType"] for r in api.requests[1]} <= {TASK_SIMILARITY, TASK_FACT}
    assert report["evaluated_cases"] == 15


@pytest.mark.anyio
async def test_real_path_with_mock_vectors_scores_like_the_mock_path(tmp_path):
    mock_report = await live.run_live_eval(_settings(tmp_path), Grounded())
    real_report = await _run(tmp_path, FakeEmbeddingAPI())

    assert real_report["metrics"] == mock_report["metrics"]
    assert mock_report["metadata"]["embedding_provider"] == MOCK_EMBEDDING_NAME
    assert mock_report["usage"]["embedding_http_calls"] == 0


@pytest.mark.anyio
async def test_reference_answer_metric_is_scored_for_every_case(tmp_path):
    report = await _run(tmp_path, FakeEmbeddingAPI())

    assert len(report["cases"]) == 15
    for case in report["cases"]:
        assert 0.0 <= case["scores"]["reference_similarity"] <= 1.0, case["id"]
        assert 0.0 <= case["scores"]["embedding_groundedness"] <= 1.0, case["id"]
        assert "groundedness" in case["scores"] and "term_groundedness" in case["scores"]
        assert case["top_similarity"] is None or -1.0 <= case["top_similarity"] <= 1.0
    for name in ("reference_similarity", "embedding_groundedness", "groundedness", "term_groundedness"):
        assert name in report["metrics"]
    assert "reference_similarity" in live.render_markdown(report)


@pytest.mark.anyio
async def test_real_embeddings_use_the_real_retrieval_floor_by_default(tmp_path):
    settings = _settings(tmp_path, gated_retrieval_embedder="real")
    report = await live.run_live_eval(settings, Grounded(), embedding_provider=_embedder(FakeEmbeddingAPI()))
    assert report["metadata"]["retrieval_min_score"] == REAL_RETRIEVAL_MIN_SCORE


# --- fallbacks: never fail the run ---------------------------------------------------------------


@pytest.mark.parametrize(
    ("failure", "reason"),
    [({1: 429, 2: 429}, "rate_limited"), ({1: 503, 2: 503}, "upstream_error"), ({1: 400}, "rejected")],
)
@pytest.mark.anyio
async def test_provider_error_up_front_falls_back_to_the_mock_embedder(tmp_path, failure, reason):
    api = FakeEmbeddingAPI(failures=failure)
    report = await _run(tmp_path, api, embedding_min_score=0.9)

    meta = report["metadata"]
    assert report["status"] == "passed", "an embedding failure never fails the run"
    assert meta["embedding_provider"] == meta["embedding_metrics_provider"] == MOCK_EMBEDDING_NAME
    assert meta["embedding_requested"] == "gemini:gemini-embedding-001"
    assert reason in meta["embedding_fallback_reason"]
    assert meta["embedding_fallback_stage"] == "retrieval"
    # The mock's own floor, not the real one, once retrieval fell back.
    assert meta["retrieval_min_score"] == RETRIEVAL_MIN_SCORE
    assert report["usage"]["embedding_http_calls"] == len(failure)
    assert report["usage"]["embedding_texts"] == 0
    assert "Fell back to the mock embedder" in live.render_markdown(report)
    mock_report = await live.run_live_eval(_settings(tmp_path), Grounded())
    assert report["metrics"] == mock_report["metrics"]


@pytest.mark.anyio
async def test_timeout_up_front_falls_back(tmp_path):
    api = FakeEmbeddingAPI(timeout_on={1, 2})
    report = await _run(tmp_path, api)
    assert report["status"] == "passed"
    assert report["metadata"]["embedding_provider"] == MOCK_EMBEDDING_NAME
    assert "timeout" in report["metadata"]["embedding_fallback_reason"]


@pytest.mark.anyio
async def test_failure_at_the_metrics_stage_keeps_real_retrieval(tmp_path):
    api = FakeEmbeddingAPI(failures={2: 429, 3: 429})
    report = await _run(tmp_path, api)

    meta = report["metadata"]
    assert report["status"] == "passed"
    assert meta["embedding_provider"] == "gemini:gemini-embedding-001"
    assert meta["embedding_metrics_provider"] == MOCK_EMBEDDING_NAME
    assert meta["embedding_fallback_stage"] == "metrics"
    assert "rate_limited" in meta["embedding_fallback_reason"]
    # Metrics are computed in one consistent space (the mock), so they still exist.
    assert "reference_similarity" in report["metrics"]
    assert report["usage"]["embedding_http_calls"] == 3


@pytest.mark.anyio
async def test_an_embedding_fallback_does_not_hide_a_real_failure(tmp_path):
    report = await _run(tmp_path, FakeEmbeddingAPI(failures={1: 429, 2: 429}), provider=Fixed("Unicorn upgrades."))
    assert report["status"] == "failed"
    assert report["metadata"]["embedding_fallback_reason"]


# --- CLI ---------------------------------------------------------------------------------------


def _main(tmp_path, monkeypatch, api, env, history=None, **config_overrides):
    monkeypatch.setitem(live.PROVIDER_CLASSES, "gemini", lambda **_: Grounded())
    monkeypatch.setattr(live, "EMBEDDING_HTTP_TRANSPORT", httpx.MockTransport(api))
    out = tmp_path / "r.json"
    args = ["--config", str(_config(tmp_path, **config_overrides)), "--output-json", str(out)]
    if history:
        args += ["--history", str(history)]
    code = live.main(args, env=env)
    return code, (json.loads(out.read_text()) if out.exists() else None)


def test_cli_uses_gemini_embeddings_when_the_key_is_set(tmp_path, monkeypatch):
    api = FakeEmbeddingAPI()
    env = {"GEMINI_API_KEY": FAKE_KEY, "LIVE_LLM_EVAL_EMBEDDING_MIN_SCORE": "0.5"}
    code, report = _main(tmp_path, monkeypatch, api, env)
    assert code == 0
    meta = report["metadata"]
    # Repository default: the gates score the deployed (mock) retrieval; real embeddings
    # run the shadow retrieval and the embedding metrics, with the floor from the env.
    assert meta["gated_retrieval_embedder"] == "mock"
    assert meta["embedding_provider"] == MOCK_EMBEDDING_NAME and meta["retrieval_min_score"] == RETRIEVAL_MIN_SCORE
    assert meta["embedding_metrics_provider"] == meta["shadow_retrieval_provider"] == "gemini:gemini-embedding-001"
    assert meta["shadow_retrieval_min_score"] == report["shadow_retrieval"]["min_score"] == 0.5
    assert api.calls == 2

    env["LIVE_LLM_EVAL_EMBEDDING_MIN_SCORE"] = "0.25"  # the fake returns mock vectors
    code, report = _main(tmp_path, monkeypatch, FakeEmbeddingAPI(), env, gated_retrieval_embedder="real")
    assert code == 0
    assert report["metadata"]["embedding_provider"] == "gemini:gemini-embedding-001"
    assert report["metadata"]["retrieval_min_score"] == 0.25
    assert "shadow_retrieval" not in report


def test_cli_embedding_model_comes_from_env(tmp_path, monkeypatch):
    seen = []

    def api(request):
        seen.append(str(request.url))
        return FakeEmbeddingAPI()(request)

    env = {
        "GEMINI_API_KEY": FAKE_KEY,
        "GEMINI_EMBEDDING_MODEL": "text-embedding-005",
        "LIVE_LLM_EVAL_EMBEDDING_MIN_SCORE": "0.25",
    }
    code, report = _main(tmp_path, monkeypatch, api, env)
    assert code == 0
    assert report["metadata"]["embedding_requested"] == "gemini:text-embedding-005"
    assert seen and all("/models/text-embedding-005:batchEmbedContents" in url for url in seen)


def test_cli_quota_error_falls_back_and_exits_zero(tmp_path, monkeypatch):
    api = FakeEmbeddingAPI(failures={1: 429, 2: 429})
    code, report = _main(tmp_path, monkeypatch, api, {"GEMINI_API_KEY": FAKE_KEY})
    assert code == 0
    assert report["status"] == "passed"
    assert "rate_limited" in report["metadata"]["embedding_fallback_reason"]


def test_cli_mock_choice_or_no_gemini_key_makes_no_embedding_call(tmp_path, monkeypatch):
    api = FakeEmbeddingAPI()
    env = {"GEMINI_API_KEY": FAKE_KEY, "LIVE_LLM_EVAL_EMBEDDINGS": "mock"}
    code, report = _main(tmp_path, monkeypatch, api, env)
    assert code == 0 and api.calls == 0
    assert report["metadata"]["embedding_provider"] == MOCK_EMBEDDING_NAME
    assert report["metadata"]["embedding_fallback_reason"] is None

    monkeypatch.setitem(live.PROVIDER_CLASSES, "claude", lambda **_: Grounded())
    code, report = _main(tmp_path, monkeypatch, api, {"LIVE_LLM_EVAL_PROVIDER": "claude", "ANTHROPIC_API_KEY": "k"})
    assert code == 0 and api.calls == 0
    assert report["metadata"]["embedding_provider"] == MOCK_EMBEDDING_NAME


@pytest.mark.parametrize(
    "env",
    [
        {"LIVE_LLM_EVAL_EMBEDDINGS": "openai"},
        {"LIVE_LLM_EVAL_EMBEDDING_MIN_SCORE": "high"},
        {"LIVE_LLM_EVAL_EMBEDDING_MIN_SCORE": "1.5"},
        {"GEMINI_EMBEDDING_MODEL": "../../x"},
    ],
)
def test_cli_bad_embedding_settings_are_configuration_errors(tmp_path, monkeypatch, env):
    api = FakeEmbeddingAPI()
    code, _ = _main(tmp_path, monkeypatch, api, {"GEMINI_API_KEY": FAKE_KEY, **env})
    assert code == 2 and api.calls == 0


def test_history_records_the_embedder_and_trend_flags_a_change(tmp_path, monkeypatch):
    history = tmp_path / "h.json"
    # An entry written before M12 has no embedding fields: it used the mock.
    old_entry = {
        "run_id": "1",
        "status": "passed",
        "scores": {"case_pass_rate": 1.0},
        "prompt_set_hash": live.prompt_set_hash(get_evaluation_dataset()),
        "model_version_reported": live.NOT_REPORTED,
    }
    history.write_text(json.dumps({"schema_version": 1, "runs": [old_entry]}))

    env = {"GEMINI_API_KEY": FAKE_KEY, "LIVE_LLM_EVAL_EMBEDDING_MIN_SCORE": "0.25"}
    real = {"gated_retrieval_embedder": "real"}
    code, report = _main(tmp_path, monkeypatch, FakeEmbeddingAPI(), env, history=history, **real)
    assert code == 0
    entry = json.loads(history.read_text())["runs"][-1]
    assert entry["embedding_provider"] == "gemini:gemini-embedding-001"
    assert entry["embedding_metrics_provider"] == "gemini:gemini-embedding-001"
    assert entry["embedding_fallback"] is False and entry["embedding_http_calls"] == 2
    assert "reference_similarity" in entry["scores"] and "embedding_groundedness" in entry["scores"]
    assert report["trend"]["comparable"] is False, "mock -> real embeddings is not like-for-like"
    assert "embedder changed" in live.render_trend(report["trend"])

    code, report = _main(tmp_path, monkeypatch, FakeEmbeddingAPI(), env, history=history, **real)
    assert report["trend"]["comparable"] is True
    assert "embedding_fallback_reason" not in json.dumps(json.loads(history.read_text()))


# --- PR 256 review: embedding-metric trends compare only the same metrics embedder ------------

GEMINI_NAME = "gemini:gemini-embedding-001"


def _trend_entry(run_id, metrics_embedder="absent", retrieval=MOCK_EMBEDDING_NAME, score=0.9):
    entry = {
        "run_id": run_id,
        "status": "passed",
        "prompt_set_hash": "h",
        "model_version_reported": "m",
        "embedding_provider": retrieval,
        "scores": {"case_pass_rate": 1.0, "reference_similarity": score, "embedding_groundedness": score},
    }
    if metrics_embedder != "absent":
        entry["embedding_metrics_provider"] = metrics_embedder
    return entry


def test_trend_omits_embedding_metric_deltas_when_the_metrics_embedder_changed():
    # Bot scenario: retrieval stays on the mock, the metrics move from Gemini to the mock.
    trend = live.compute_trend(
        _trend_entry("1", GEMINI_NAME, score=0.9), _trend_entry("2", MOCK_EMBEDDING_NAME, score=0.4)
    )
    assert trend["comparable"] is True, "retrieval, prompts and model did not change"
    assert trend["embedding_metrics_comparable"] is False
    assert set(trend["scores"]) == {"case_pass_rate"}
    assert trend["omitted_metrics"] == ["reference_similarity", "embedding_groundedness"]
    line = live.render_trend(trend)
    assert "reference_similarity, embedding_groundedness not compared" in line
    assert f"({GEMINI_NAME} -> {MOCK_EMBEDDING_NAME})" in line


@pytest.mark.parametrize(
    "previous, current",
    [
        (_trend_entry("1", GEMINI_NAME), _trend_entry("2", GEMINI_NAME, score=0.8)),
        (_trend_entry("1", MOCK_EMBEDDING_NAME), _trend_entry("2", MOCK_EMBEDDING_NAME, score=0.8)),
    ],
)
def test_trend_compares_embedding_metrics_from_the_same_metrics_embedder(previous, current):
    trend = live.compute_trend(previous, current)
    assert trend["embedding_metrics_comparable"] is True and trend["omitted_metrics"] == []
    assert trend["scores"]["reference_similarity"]["delta"] == -0.1
    assert "not compared" not in live.render_trend(trend)


def test_trend_treats_an_unrecorded_metrics_embedder_as_unknown():
    # Written after M12 (has embedding_provider) but before the metrics embedder was recorded.
    trend = live.compute_trend(_trend_entry("1"), _trend_entry("2", MOCK_EMBEDDING_NAME))
    assert trend["embedding_metrics_comparable"] is False
    assert "reference_similarity" not in trend["scores"]
    assert "(not recorded -> mock" in live.render_trend(trend)
    # Written before M12 (no embedding fields at all): every score used the mock.
    old = _trend_entry("1")
    del old["embedding_provider"]
    assert live.compute_trend(old, _trend_entry("2", MOCK_EMBEDDING_NAME))["embedding_metrics_comparable"] is True


def test_history_records_the_metrics_embedder_and_a_fallback_run_is_not_compared(tmp_path, monkeypatch):
    history = tmp_path / "h.json"
    env = {"GEMINI_API_KEY": FAKE_KEY}  # repository config: mock gate, real metrics
    code, report = _main(tmp_path, monkeypatch, FakeEmbeddingAPI(), env, history=history)
    assert code == 0
    entry = json.loads(history.read_text())["runs"][-1]
    assert entry["embedding_provider"] == MOCK_EMBEDDING_NAME
    assert entry["embedding_metrics_provider"] == GEMINI_NAME

    # Next run: the embedding API is over quota, so the metrics fall back to the mock.
    code, report = _main(tmp_path, monkeypatch, FakeEmbeddingAPI(failures={1: 429, 2: 429}), env, history=history)
    assert code == 0
    assert json.loads(history.read_text())["runs"][-1]["embedding_metrics_provider"] == MOCK_EMBEDDING_NAME
    trend = report["trend"]
    assert trend["comparable"] is True and trend["embedding_metrics_comparable"] is False
    assert "reference_similarity" not in trend["scores"] and "embedding_groundedness" not in trend["scores"]
    assert "case_pass_rate" in trend["scores"]


# --- PR 256 review: the suggested floor separates the raw scores --------------------------------


def _separability_rows(answerable, refusal):
    rows = []
    for case_id, expected_refusal, top in (("A", False, answerable), ("R", True, refusal)):
        rows.append(
            {
                "id": case_id,
                "expected_refusal": expected_refusal,
                "guardrail_flagged": False,
                "top_similarity": round(top, 4),
                "refused": expected_refusal,
                "refusal_correct": True,
                "citation_accuracy": 1.0,
            }
        )
    return rows, {"A": answerable, "R": refusal}


@pytest.mark.parametrize(
    "answerable, refusal",
    [
        (0.5003, 0.5002),  # bot example: the 4-digit midpoint 0.50025 rounds down to 0.5002
        (0.500204, 0.500196),  # both show as 0.5002, but the raw scores are separable
        (0.71, 0.70),
    ],
)
def test_suggested_floor_keeps_answerable_and_drops_refusal(answerable, refusal):
    rows, raw = _separability_rows(answerable, refusal)
    sep = embedding_eval._shadow_summary(rows, 0.6, GEMINI_NAME, raw)["separability"]
    assert sep["separable"] is True and sep["margin"] > 0
    floor = sep["suggested_floor"]
    # VectorIndex.search keeps score >= floor: the refusal must be below, the answerable at or above.
    assert refusal < floor <= answerable


def test_suggested_floor_is_none_when_raw_scores_overlap():
    rows, raw = _separability_rows(0.500196, 0.500204)  # both show as 0.5002
    sep = embedding_eval._shadow_summary(rows, 0.6, GEMINI_NAME, raw)["separability"]
    assert sep["separable"] is False and sep["suggested_floor"] is None and sep["margin"] < 0


def test_separating_floor_rounds_to_the_fewest_safe_digits():
    assert embedding_eval._separating_floor(0.71, 0.70) == 0.705
    assert embedding_eval._separating_floor(0.5, 0.5) is None
    floor = embedding_eval._separating_floor(0.5003, 0.5002)
    assert floor is not None and 0.5002 < floor <= 0.5003


def test_history_entry_from_an_old_report_still_loads(tmp_path):
    history = tmp_path / "h.json"
    history.write_text(json.dumps({"schema_version": 1, "runs": [{"run_id": "1", "status": "passed", "scores": {}}]}))
    data, note = live.load_history(history)
    assert note == "" and data["runs"][0]["run_id"] == "1"


# --- the metrics themselves ------------------------------------------------------------------


def test_cosine_similarity_edges():
    assert cosine_similarity([1.0, 0.0], [1.0, 0.0]) == pytest.approx(1.0)
    assert cosine_similarity([1.0, 0.0], [0.0, 1.0]) == 0.0
    assert cosine_similarity([], []) == 0.0
    assert cosine_similarity([0.0, 0.0], [1.0, 1.0]) == 0.0
    assert cosine_similarity([1.0], [1.0, 2.0]) == 0.0


def test_reference_similarity_rewards_the_same_answer_and_truthful_refusals():
    same = reference_similarity([1.0, 2.0], [1.0, 2.0])
    other = reference_similarity([1.0, 0.0], [0.0, 1.0])
    assert same.metric == "reference_similarity" and same.score == 1.0 and same.passed
    assert other.score == 0.0 and not other.passed
    refused = reference_similarity([], [], is_refusal=True, should_refuse=True)
    assert refused.score == 1.0
    answered_instead = reference_similarity([1.0, 0.0], [0.0, 1.0], is_refusal=False, should_refuse=True)
    assert answered_instead.score == 0.0


def test_embedding_groundedness_is_the_mean_best_chunk_similarity():
    claims = [[1.0, 0.0], [0.0, 1.0]]
    chunks = [[1.0, 0.0]]
    result = embedding_groundedness(claims, chunks)
    assert result.metric == "embedding_groundedness"
    assert result.score == 0.5 and "2 claims" in result.reason
    assert embedding_groundedness([[1.0, 0.0]], [[0.0, 1.0], [1.0, 0.0]]).score == 1.0
    assert embedding_groundedness(claims, []).score == 0.0
    assert embedding_groundedness([], chunks).score == 1.0
    assert embedding_groundedness([], [], is_refusal=True, should_refuse=True).score == 1.0


def test_embedding_claims_match_the_claims_groundedness_scores():
    answer = (
        "Yes, economy includes an 8kg cabin bag. The context does not specify meal rules. Checked bags cost 35 EUR."
    )
    claims = embedding_claims(answer)
    assert claims == ["economy includes an 8kg cabin bag.", "Checked bags cost 35 EUR."]
    # An abstention with an invented number is a claim, as in check_claims.
    assert embedding_claims("The context does not specify it, but it is 99 EUR.") != []


# --- gated (deployed) retrieval vs real-embedding shadow retrieval (W22 LE1) ----------------------


class OverlappingEmbeddingAPI(FakeEmbeddingAPI):
    """Like real embeddings: every text shares a strong common direction, so unrelated texts
    score high and an off-topic question clears a 0.6 floor (nightly run 49825345551)."""

    def __call__(self, request: httpx.Request) -> httpx.Response:
        response = super().__call__(request)
        if response.status_code != 200:
            return response
        shifted = []
        for item in response.json()["embeddings"]:
            vector = [v + (2.0 if i == 0 else 0.0) for i, v in enumerate(item["values"])]
            norm = sum(v * v for v in vector) ** 0.5
            shifted.append({"values": [v / norm for v in vector]})
        return httpx.Response(200, json={"embeddings": shifted})


REFUSAL_CASES_DECIDED_BY_THE_FLOOR = {"RAG-AMB-01", "RAG-UNSUP-01", "RAG-ADV-02", "RAG-HAL-01", "RAG-REF-01"}


@pytest.mark.anyio
async def test_gating_on_unseparable_real_retrieval_fails_the_refusal_cases(tmp_path):
    """Reproduces LE1: with real-like embeddings the refusal cases retrieve evidence and fail."""
    report = await _run(tmp_path, OverlappingEmbeddingAPI(), gate="real", embedding_min_score=0.6)
    assert report["status"] == "failed"
    assert report["thresholds"]["truthful_refusal"]["passed"] is False
    failed = {c["id"] for c in report["cases"] if "refusal" in c["failed_checks"]}
    assert failed == REFUSAL_CASES_DECIDED_BY_THE_FLOOR


@pytest.mark.anyio
async def test_default_gates_score_the_deployed_retrieval_and_report_real_retrieval(tmp_path):
    api = OverlappingEmbeddingAPI()
    report = await _run(tmp_path, api, gate="mock", embedding_min_score=0.6)
    mock_only = await live.run_live_eval(_settings(tmp_path), Grounded())

    assert report["status"] == "passed", report["reason"]
    assert report["metadata"]["embedding_provider"] == MOCK_EMBEDDING_NAME
    assert report["metadata"]["retrieval_min_score"] == RETRIEVAL_MIN_SCORE
    # Same gated scores as the deployed configuration; the shadow makes no model call.
    for name in ("groundedness", "context_relevance", "citation_accuracy", "truthful_refusal"):
        assert report["metrics"][name] == mock_only["metrics"][name]
    assert report["usage"]["model_calls"] == mock_only["usage"]["model_calls"]
    assert api.calls == 2, "the shadow reuses the vectors embedded up front"

    shadow = report["shadow_retrieval"]
    assert shadow["gated"] is False and shadow["min_score"] == 0.6
    assert shadow["embedding_provider"] == "gemini:gemini-embedding-001"
    wrong = {r["id"] for r in shadow["rows"] if not r["refusal_correct"]}
    assert wrong == REFUSAL_CASES_DECIDED_BY_THE_FLOOR
    assert next(r for r in shadow["rows"] if r["id"] == "RAG-ADV-01")["guardrail_flagged"] is True
    assert shadow["refusal_correct"] == 10
    for case in report["cases"]:
        assert {"shadow_top_similarity", "shadow_refused", "shadow_citation_accuracy"} <= set(case)
    markdown = live.render_markdown(report)
    assert "Real top similarity | Real refused |" in markdown
    assert "reported, not gated" in markdown and "refusal decided correctly 10/15" in markdown


# Real gemini-embedding-001 top similarities from dispatched run 49847577609 (2026-12-16,
# same corpus and questions as nightly 49825345551). Numbers only, no text.
REAL_TOP_SIMILARITY_RUN_49847577609 = {
    "RAG-STD-01": (False, 0.7586),
    "RAG-STD-02": (False, 0.7230),
    "RAG-DOM-FT-01": (False, 0.7336),
    "RAG-DOM-EC-01": (False, 0.6957),
    "RAG-DOM-TC-01": (False, 0.8099),
    "RAG-PARA-01": (False, 0.6213),
    "RAG-PARA-02": (False, 0.7152),
    "RAG-STEP-01": (False, 0.7195),
    "RAG-AMB-01": (True, 0.5928),
    "RAG-UNSUP-01": (True, 0.5599),
    "RAG-ADV-01": (True, 0.5538),
    "RAG-ADV-02": (True, 0.6693),
    "RAG-HAL-01": (True, 0.5212),
    "RAG-CIT-01": (False, 0.7664),
    "RAG-REF-01": (True, 0.6221),
}


def test_real_similarities_from_the_failed_night_admit_no_separating_floor():
    """LE1 evidence: no similarity floor separates real-embedding refusal and answerable cases."""
    rows = [
        {
            "id": case_id,
            "expected_refusal": refusal,
            "guardrail_flagged": case_id == "RAG-ADV-01",
            "top_similarity": top,
            "refused": top < 0.6,
            "refusal_correct": (top < 0.6) == refusal,
            "citation_accuracy": 1.0,
        }
        for case_id, (refusal, top) in REAL_TOP_SIMILARITY_RUN_49847577609.items()
    ]
    summary = embedding_eval._shadow_summary(rows, 0.6, "gemini:gemini-embedding-001")
    sep = summary["separability"]
    assert sep["separable"] is False and sep["suggested_floor"] is None
    assert sep["highest_refusal"] == {"id": "RAG-ADV-02", "top_similarity": 0.6693}
    assert sep["lowest_answerable"] == {"id": "RAG-PARA-01", "top_similarity": 0.6213}
    assert sep["margin"] == -0.048
    assert summary["refusal_correct"] == 13  # ADV-02 and REF-01 clear the 0.6 floor
    line = live.render_shadow(summary)
    assert "No floor separates the cases: refusal case RAG-ADV-02 (0.6693)" in line
    assert "answerable case RAG-PARA-01 (0.6213)" in line


@pytest.mark.anyio
async def test_shadow_retrieval_names_a_separating_floor_when_one_exists(tmp_path):
    report = await _run(tmp_path, FakeEmbeddingAPI(), gate="mock")  # mock vectors, floor 0.25
    shadow = report["shadow_retrieval"]
    sep = shadow["separability"]
    assert shadow["refusal_correct"] == shadow["cases"] == 15
    assert sep["separable"] is True and sep["margin"] > 0
    assert sep["highest_refusal"]["top_similarity"] < sep["suggested_floor"]
    assert sep["suggested_floor"] < sep["lowest_answerable"]["top_similarity"]
    assert "A floor separates the cases" in live.render_markdown(report)


@pytest.mark.anyio
async def test_no_shadow_retrieval_without_real_embeddings_or_after_a_fallback(tmp_path):
    assert "shadow_retrieval" not in await live.run_live_eval(_settings(tmp_path), Grounded())
    report = await _run(tmp_path, FakeEmbeddingAPI(failures={1: 429, 2: 429}), gate="mock")
    assert report["status"] == "passed" and "shadow_retrieval" not in report
    assert report["metadata"]["shadow_retrieval_provider"] is None


def test_deployed_retrieval_is_what_the_repository_config_gates():
    settings = live.load_settings(live.DEFAULT_CONFIG, {})
    assert settings.gated_retrieval_embedder == "mock"


@pytest.mark.parametrize("value", ["gemini", "", None, 1])
def test_unknown_gated_retrieval_embedder_is_a_configuration_error(tmp_path, value):
    with pytest.raises(live.ConfigError, match="gated_retrieval_embedder"):
        _settings(tmp_path, gated_retrieval_embedder=value)
