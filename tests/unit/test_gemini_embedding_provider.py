"""GeminiEmbeddingProvider (gap review M12): batchEmbedContents through a fake HTTP layer.

Hermetic: every test uses httpx.MockTransport; no network, no real key. Covers the
request shape, batching and call counting, and every failure the live evaluation must
fall back on (HTTP 429, 503, timeout, other errors).
"""

import json

import httpx
import pytest

from app.core.ai_provider import (
    DEFAULT_GEMINI_EMBEDDING_MODEL,
    EmbeddingProvider,
    GeminiEmbeddingProvider,
    ProviderUnavailableError,
)

FAKE_KEY = "test-key-not-a-secret"


def _vector(text: str) -> list[float]:
    """Deterministic 3-d vector per text, so tests can check order."""
    return [float(len(text)), float(sum(map(ord, text)) % 97), 1.0]


class FakeGemini:
    """Fake batchEmbedContents API: records requests, answers from a queue of statuses."""

    def __init__(self, statuses=None, headers=None):
        self.requests: list[httpx.Request] = []
        self.statuses = list(statuses or [])
        self.headers = headers or {}

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        status = self.statuses.pop(0) if self.statuses else 200
        if status != 200:
            return httpx.Response(status, headers=self.headers, json={"error": {"code": status, "message": "quota"}})
        body = json.loads(request.content)
        return httpx.Response(
            200, json={"embeddings": [{"values": _vector(r["content"]["parts"][0]["text"])} for r in body["requests"]]}
        )

    @property
    def payloads(self):
        return [json.loads(r.content) for r in self.requests]


def _provider(fake, **kwargs):
    kwargs.setdefault("sleep", lambda _s: None)
    return GeminiEmbeddingProvider(api_key=FAKE_KEY, transport=httpx.MockTransport(fake), **kwargs)


def test_is_an_embedding_provider_with_the_default_model():
    provider = _provider(FakeGemini())
    assert isinstance(provider, EmbeddingProvider)
    assert provider.model == DEFAULT_GEMINI_EMBEDDING_MODEL == "gemini-embedding-001"


def test_success_sends_one_batched_request_with_key_in_header_not_url():
    fake = FakeGemini()
    provider = _provider(fake, model="gemini-embedding-001", task_type="RETRIEVAL_DOCUMENT")

    vectors = provider.embed(["baggage allowance", "refund policy"])

    assert vectors == [_vector("baggage allowance"), _vector("refund policy")]
    assert len(fake.requests) == 1
    request = fake.requests[0]
    assert str(request.url) == (
        "https://generativelanguage.googleapis.com/v1beta/models/gemini-embedding-001:batchEmbedContents"
    )
    assert request.headers["x-goog-api-key"] == FAKE_KEY
    assert FAKE_KEY not in str(request.url)
    sent = fake.payloads[0]["requests"]
    assert [r["content"]["parts"][0]["text"] for r in sent] == ["baggage allowance", "refund policy"]
    assert all(r["model"] == "models/gemini-embedding-001" for r in sent)
    assert all(r["taskType"] == "RETRIEVAL_DOCUMENT" for r in sent)
    assert all(r["outputDimensionality"] == 768 for r in sent)
    assert provider.http_calls == 1 and provider.texts_embedded == 2


def test_configured_model_is_used_in_url_and_requests():
    fake = FakeGemini()
    _provider(fake, model="text-embedding-005").embed(["x"])
    assert "/models/text-embedding-005:batchEmbedContents" in str(fake.requests[0].url)
    assert fake.payloads[0]["requests"][0]["model"] == "models/text-embedding-005"


def test_batching_splits_into_calls_of_batch_size_and_keeps_order():
    fake = FakeGemini()
    provider = _provider(fake, batch_size=100)
    texts = [f"text {i}" for i in range(250)]

    vectors = provider.embed(texts)

    assert vectors == [_vector(t) for t in texts]
    assert [len(p["requests"]) for p in fake.payloads] == [100, 100, 50]
    assert provider.http_calls == 3 and provider.texts_embedded == 250


def test_call_count_accumulates_and_empty_input_makes_no_call():
    fake = FakeGemini()
    provider = _provider(fake)
    assert provider.embed([]) == []
    provider.embed(["a"])
    provider.embed(["b", "c"])
    assert provider.http_calls == 2 and provider.texts_embedded == 3
    assert len(fake.requests) == 2


def test_task_types_can_differ_within_one_batch():
    fake = FakeGemini()
    provider = _provider(fake)
    provider.embed_tasks([("q", "RETRIEVAL_QUERY"), ("d", "RETRIEVAL_DOCUMENT"), ("plain", None)])
    sent = fake.payloads[0]["requests"]
    assert [r.get("taskType") for r in sent] == ["RETRIEVAL_QUERY", "RETRIEVAL_DOCUMENT", None]
    assert len(fake.requests) == 1


@pytest.mark.parametrize(
    ("status", "reason"),
    [(429, "rate_limited"), (503, "upstream_error")],
)
def test_429_and_503_retry_once_then_raise_provider_unavailable(status, reason):
    sleeps = []
    fake = FakeGemini(statuses=[status, status], headers={"retry-after": "2"})
    provider = _provider(fake, sleep=sleeps.append)

    with pytest.raises(ProviderUnavailableError) as info:
        provider.embed(["baggage"])

    assert info.value.reason == reason and info.value.status_code == status
    assert provider.http_calls == 2 and provider.texts_embedded == 0
    assert sleeps == [2.0]  # Retry-After honoured, bounded
    assert FAKE_KEY not in str(info.value) and "baggage" not in str(info.value)


def test_a_retry_that_succeeds_returns_vectors():
    fake = FakeGemini(statuses=[429])
    provider = _provider(fake)
    assert provider.embed(["a"]) == [_vector("a")]
    assert provider.http_calls == 2


def test_no_retry_when_max_retries_is_zero():
    fake = FakeGemini(statuses=[429])
    provider = _provider(fake, max_retries=0)
    with pytest.raises(ProviderUnavailableError, match="rate_limited"):
        provider.embed(["a"])
    assert provider.http_calls == 1


def test_timeout_raises_provider_unavailable_timeout():
    calls = []

    def slow(request):
        calls.append(request)
        raise httpx.ReadTimeout("timed out", request=request)

    provider = GeminiEmbeddingProvider(
        api_key=FAKE_KEY, transport=httpx.MockTransport(slow), max_retries=0, sleep=lambda _s: None
    )
    with pytest.raises(ProviderUnavailableError) as info:
        provider.embed(["a"])
    assert info.value.reason == "timeout"
    assert len(calls) == 1


def test_small_timeouts_are_set_on_the_client():
    provider = _provider(FakeGemini())
    assert provider.connect_timeout_s <= 5 and provider.read_timeout_s <= 20


def test_other_client_errors_are_rejected_without_retry():
    fake = FakeGemini(statuses=[400])
    provider = _provider(fake)
    with pytest.raises(ProviderUnavailableError) as info:
        provider.embed(["a"])
    assert info.value.reason == "rejected" and info.value.status_code == 400
    assert provider.http_calls == 1


@pytest.mark.parametrize(
    "body",
    [
        {"embeddings": []},
        {"embeddings": [{"values": [1.0]}, {"values": [1.0]}]},
        {"nothing": True},
        {"embeddings": [{"values": ["x"]}]},
        [],
    ],
)
def test_malformed_response_raises(body):
    provider = GeminiEmbeddingProvider(
        api_key=FAKE_KEY, transport=httpx.MockTransport(lambda r: httpx.Response(200, json=body))
    )
    with pytest.raises(ProviderUnavailableError) as info:
        provider.embed(["a"])
    assert info.value.reason == "malformed_response"


def test_long_texts_are_cut_below_the_input_limit():
    fake = FakeGemini()
    _provider(fake).embed(["word " * 5000])
    assert len(fake.payloads[0]["requests"][0]["content"]["parts"][0]["text"]) <= 6000


@pytest.mark.parametrize(
    "kwargs",
    [
        {"api_key": ""},
        {"api_key": FAKE_KEY, "model": "../secrets"},
        {"api_key": FAKE_KEY, "model": "Gemini Embedding"},
        {"api_key": FAKE_KEY, "task_type": "NOT_A_TASK"},
        {"api_key": FAKE_KEY, "batch_size": 0},
        {"api_key": FAKE_KEY, "batch_size": 101},
    ],
)
def test_invalid_configuration_is_refused(kwargs):
    with pytest.raises(ValueError):
        GeminiEmbeddingProvider(**kwargs)


def test_unknown_task_type_in_a_call_is_refused_before_any_request():
    fake = FakeGemini()
    with pytest.raises(ValueError):
        _provider(fake).embed(["a"], task_type="NOPE")
    assert fake.requests == []
