import asyncio
import logging
import math
import random
import re
import time
from abc import ABC, abstractmethod
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

import httpx

from app.core.config import SUPPORTED_AI_PROVIDERS, settings

logger = logging.getLogger("qahub.ai_provider")


@dataclass
class AIResponse:
    text: str
    model: str
    provider: str
    input_tokens: int | None = None
    output_tokens: int | None = None
    latency_ms: int | None = None
    # True: cut at the provider's output limit. False: the provider reported a normal end.
    # None: not known (mock answer, or an end reason that is neither).
    truncated: bool | None = None


class AIProvider(ABC):
    @abstractmethod
    async def generate(self, prompt: str, system: str | None = None, temperature: float = 0.0) -> AIResponse:
        raise NotImplementedError


class EmbeddingProvider(ABC):
    @abstractmethod
    def embed(self, texts: list[str]) -> list[list[float]]:
        raise NotImplementedError


import zlib


class MockEmbeddingProvider(EmbeddingProvider):
    """Deterministic, offline embedding generator using uniform term hashing and L2 normalization."""

    _STOPWORDS = {
        "a",
        "an",
        "the",
        "is",
        "are",
        "was",
        "were",
        "in",
        "on",
        "at",
        "to",
        "for",
        "of",
        "and",
        "or",
        "by",
        "with",
        "be",
        "all",
        "as",
        "it",
    }

    def __init__(self, dim: int = 384):
        self.dim = dim

    def embed(self, texts: list[str]) -> list[list[float]]:
        return [self._vectorize(t) for t in texts]

    def _vectorize(self, text: str) -> list[float]:
        vec = [0.0] * self.dim
        words = re.findall(r"\w+", text.lower())
        if not words:
            return vec
        for word in words:
            if word in self._STOPWORDS:
                continue
            h = zlib.crc32(word.encode("utf-8")) % self.dim
            vec[h] += 1.0
            if len(word) >= 4:
                hp = zlib.crc32((word[:4] + "*").encode("utf-8")) % self.dim
                vec[hp] += 0.8
        norm = math.sqrt(sum(v * v for v in vec))
        if norm > 0:
            vec = [round(v / norm, 6) for v in vec]
        return vec


class MockAIProvider(AIProvider):
    """Deterministic, provider-independent mock for unit testing and offline evaluation."""

    provider_name = "mock"
    is_mock = True

    def __init__(self, model_name: str = "mock-qa-model"):
        self.model_name = model_name
        self.custom_responses: dict[str, str] = {}

    def register_response(self, prompt_substring: str, response_text: str):
        self.custom_responses[prompt_substring] = response_text

    async def generate(self, prompt: str, system: str | None = None, temperature: float = 0.0) -> AIResponse:
        start_time = time.perf_counter()

        text = None
        for key, resp in self.custom_responses.items():
            if key.lower() in prompt.lower():
                text = resp
                break

        if text is None:
            if "Context Information:\n" in prompt:
                ctx_start = prompt.find("Context Information:\n") + len("Context Information:\n")
                ctx_end = prompt.find("\n\nQuestion:", ctx_start)
                context_block = prompt[ctx_start:ctx_end].strip() if ctx_end != -1 else prompt[ctx_start:].strip()
                if context_block:
                    lines = [line.strip() for line in context_block.splitlines() if line.strip()]
                    clean_lines = [re.sub(r"^\[.*?\]:\s*", "", line) for line in lines]
                    first_evidence = clean_lines[0] if clean_lines else context_block
                    text = f"Based on the provided documentation: {first_evidence}"
                else:
                    text = "No relevant domain knowledge was found in the indexed sources to answer this question."

            if text is None:
                text = f"Mock response for prompt: {prompt[:80]}"

        latency_ms = int((time.perf_counter() - start_time) * 1000)
        return AIResponse(
            text=text,
            model=self.model_name,
            provider="mock",
            input_tokens=len(prompt.split()),
            output_tokens=len(text.split()),
            latency_ms=max(latency_ms, 1),
        )


# --- Reliability policy for real provider calls (roadmap P2-4) ---------------
# Settings has no field for these yet, so they are module constants; every
# provider also takes them as constructor arguments (tests use that).
CONNECT_TIMEOUT_S = 3.0
READ_TIMEOUT_S = 20.0
# Hard deadline for one generate() call, retries and backoff included. It equals
# the old single-request timeout, so a call never takes longer than before.
CALL_DEADLINE_S = 30.0
# Output-token cap of one answer. Sent as Claude "max_tokens" and OpenAI
# "max_completion_tokens" (OpenAI deprecated "max_tokens").
MAX_OUTPUT_TOKENS = 1024
# Sent as Gemini maxOutputTokens, which also counts thinking tokens, and gemini-2.5-flash
# thinks by default. The cap is larger so that thinking leaves room for the answer; it is a
# chosen value, not a vendor recommendation. Source, page dated 2026-10-14:
# https://ai.google.dev/gemini-api/docs/generate-content/thinking
GEMINI_MAX_OUTPUT_TOKENS = 4096
# Retries after the first attempt, only for timeouts, transport errors, 429, 5xx.
MAX_RETRIES = 2
BACKOFF_BASE_S = 0.5
MAX_BACKOFF_S = 4.0

RETRYABLE_STATUS = frozenset({408, 429, 500, 502, 503, 504})


class ProviderUnavailableError(httpx.HTTPError):
    """A real AI provider could not produce an answer.

    Raised instead of returning error text as if it were the model's answer.
    The message names only the provider, a reason code, the HTTP status and the
    attempt count: never the prompt, the response body, the URL or the key.

    It subclasses httpx.HTTPError so existing callers that already handle
    httpx errors (ai-engine/run_live_llm_eval.py) keep working unchanged.

    reason is one of: "timeout", "transport_error", "rate_limited",
    "upstream_error" (5xx), "rejected" (other 4xx, not retried),
    "malformed_response", "output_limit" (the answer was cut before any text).
    """

    def __init__(
        self,
        provider: str,
        reason: str,
        *,
        status_code: int | None = None,
        attempts: int = 1,
    ):
        self.provider = provider
        self.reason = reason
        self.status_code = status_code
        self.attempts = attempts
        status = f", HTTP {status_code}" if status_code is not None else ""
        super().__init__(f"{provider} provider unavailable ({reason}{status}, {attempts} attempt(s))")

    @property
    def retryable(self) -> bool:
        return self.reason in {"timeout", "transport_error", "rate_limited", "upstream_error"}


def _retry_after_seconds(response: httpx.Response) -> float | None:
    value = response.headers.get("retry-after", "").strip()
    try:
        seconds = float(value)
    except ValueError:
        return None
    return seconds if seconds >= 0 else None


@dataclass(frozen=True)
class _ParsedAnswer:
    text: str
    truncated: bool | None


def _parsed_answer(
    read_text: Callable[[], Any], end_reason: Any, *, cut: tuple[str, ...], normal: tuple[str, ...]
) -> _ParsedAnswer:
    """The answer text and whether the provider's end reason says that it was cut.

    A cut answer may come without any text part: that is an empty text, not a
    malformed answer. In every other case a missing text raises, as before.
    """
    truncated = True if end_reason in cut else False if end_reason in normal else None
    try:
        text = read_text()
    except (KeyError, IndexError, TypeError):
        if not truncated:
            raise
        text = ""
    if text is None and truncated:
        text = ""
    if not isinstance(text, str):
        raise TypeError("answer text is not a string")
    return _ParsedAnswer(text, truncated)


class _HTTPProvider(AIProvider):
    """Shared timeout / retry / deadline logic for the real HTTP providers."""

    provider_name = "http"

    def __init__(
        self,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        connect_timeout_s: float = CONNECT_TIMEOUT_S,
        read_timeout_s: float = READ_TIMEOUT_S,
        deadline_s: float = CALL_DEADLINE_S,
        max_retries: int = MAX_RETRIES,
        backoff_base_s: float = BACKOFF_BASE_S,
        sleep: Callable[[float], Awaitable[Any]] | None = None,
    ):
        self._transport = transport
        self.connect_timeout_s = connect_timeout_s
        self.read_timeout_s = read_timeout_s
        self.deadline_s = deadline_s
        self.max_retries = max(0, max_retries)
        self.backoff_base_s = max(0.0, backoff_base_s)
        self._sleep = sleep or asyncio.sleep

    @property
    def model_name(self) -> str:
        """The model this provider calls (reported by GET /ai/providers)."""
        return getattr(self, "model", self.provider_name)

    @property
    def is_mock(self) -> bool:
        """True without an API key: generate() then returns a deterministic offline answer."""
        return not getattr(self, "api_key", "")

    def _backoff(self, attempt: int, response: httpx.Response | None) -> float:
        delay = self.backoff_base_s * (2 ** (attempt - 1))
        if delay:
            delay *= 1 + random.uniform(0, 0.25)  # jitter so clients do not retry in step
        if response is not None:
            retry_after = _retry_after_seconds(response)
            if retry_after is not None:
                delay = max(delay, retry_after)
        return min(delay, MAX_BACKOFF_S)

    async def _post_json(
        self,
        url: str,
        *,
        headers: dict[str, str],
        payload: dict[str, Any],
        parse: Callable[[Any], _ParsedAnswer],
    ) -> _ParsedAnswer:
        """POST with a per-request timeout, bounded retries and an overall deadline.

        Returns the parsed answer or raises ProviderUnavailableError.
        """
        started = time.monotonic()
        timeout = httpx.Timeout(self.read_timeout_s, connect=self.connect_timeout_s)
        client_kwargs: dict[str, Any] = {"timeout": timeout}
        if self._transport is not None:
            client_kwargs["transport"] = self._transport

        attempt = 0
        async with httpx.AsyncClient(**client_kwargs) as client:
            while True:
                attempt += 1
                response: httpx.Response | None = None
                remaining = self.deadline_s - (time.monotonic() - started)
                if remaining <= 0:
                    raise ProviderUnavailableError(self.provider_name, "timeout", attempts=attempt - 1)
                try:
                    response = await asyncio.wait_for(
                        client.post(url, headers=headers, json=payload), timeout=remaining
                    )
                except (asyncio.TimeoutError, httpx.TimeoutException):
                    error = ProviderUnavailableError(self.provider_name, "timeout", attempts=attempt)
                except httpx.HTTPError:
                    error = ProviderUnavailableError(self.provider_name, "transport_error", attempts=attempt)
                else:
                    status = response.status_code
                    if status < 400:
                        try:
                            answer = parse(response.json())
                        except (ValueError, KeyError, IndexError, TypeError, AttributeError):
                            # Not retried: the same request would get the same shape.
                            raise ProviderUnavailableError(
                                self.provider_name,
                                "malformed_response",
                                status_code=status,
                                attempts=attempt,
                            ) from None
                        if answer.truncated and not answer.text.strip():
                            # Not retried: the same request would hit the same limit.
                            raise ProviderUnavailableError(
                                self.provider_name, "output_limit", status_code=status, attempts=attempt
                            )
                        return answer
                    if status == 429:
                        reason = "rate_limited"
                    elif status in RETRYABLE_STATUS:
                        reason = "upstream_error"
                    else:
                        reason = "rejected"
                    error = ProviderUnavailableError(self.provider_name, reason, status_code=status, attempts=attempt)

                # Never log the prompt, the response body, the URL or the key.
                logger.warning(
                    "AI provider %s attempt %d failed: %s (status=%s)",
                    self.provider_name,
                    attempt,
                    error.reason,
                    error.status_code,
                )
                if not error.retryable or attempt > self.max_retries:
                    raise error from None
                delay = self._backoff(attempt, response)
                if time.monotonic() - started + delay >= self.deadline_s:
                    raise error from None
                if delay:
                    await self._sleep(delay)


class GeminiProvider(_HTTPProvider):
    """Google Gemini AI Provider implementation."""

    provider_name = "gemini"

    def __init__(
        self,
        api_key: str | None = None,
        model: str | None = None,
        seed: int | None = None,
        **http_options: Any,
    ):
        super().__init__(**http_options)
        # None means "use Settings"; an explicit "" means "no key" (offline mock).
        self.api_key = settings.gemini_api_key if api_key is None else api_key
        self.model = model or settings.gemini_model
        # Optional sampling seed (generationConfig.seed). None sends no seed, as before.
        self.seed = seed

    async def generate(self, prompt: str, system: str | None = None, temperature: float = 0.0) -> AIResponse:
        if not self.api_key:
            return AIResponse(
                text="[Gemini Mock]: API key not configured. Returning deterministic response.",
                model=self.model,
                provider="gemini",
                input_tokens=len(prompt.split()),
                output_tokens=10,
                latency_ms=5,
            )

        start = time.perf_counter()
        # The key travels in a header, not the URL, so it never lands in an
        # exception message, a proxy log or an access log.
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{self.model}:generateContent"
        headers = {"x-goog-api-key": self.api_key, "content-type": "application/json"}
        payload: dict[str, Any] = {
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {"temperature": temperature, "maxOutputTokens": GEMINI_MAX_OUTPUT_TOKENS},
        }
        if self.seed is not None:
            payload["generationConfig"]["seed"] = self.seed
        if system:
            payload["systemInstruction"] = {"parts": [{"text": system}]}

        def parse(data: Any) -> _ParsedAnswer:
            candidate = data["candidates"][0]
            return _parsed_answer(
                lambda: candidate["content"]["parts"][0]["text"],
                candidate.get("finishReason"),
                cut=("MAX_TOKENS",),
                normal=("STOP",),
            )

        answer = await self._post_json(url, headers=headers, payload=payload, parse=parse)
        return AIResponse(
            text=answer.text,
            truncated=answer.truncated,
            model=self.model,
            provider="gemini",
            input_tokens=len(prompt.split()),
            output_tokens=len(answer.text.split()),
            latency_ms=int((time.perf_counter() - start) * 1000),
        )


class ClaudeProvider(_HTTPProvider):
    """Anthropic Claude AI Provider implementation."""

    provider_name = "claude"

    def __init__(
        self,
        api_key: str | None = None,
        # The model that the live evaluation runs and prices (.qa/live-llm-eval.json).
        model: str = "claude-haiku-4-5",
        **http_options: Any,
    ):
        super().__init__(**http_options)
        self.api_key = settings.anthropic_api_key if api_key is None else api_key
        self.model = model

    async def generate(self, prompt: str, system: str | None = None, temperature: float = 0.0) -> AIResponse:
        if not self.api_key:
            return AIResponse(
                text="[Claude Mock]: API key not configured. Returning deterministic response.",
                model=self.model,
                provider="claude",
                input_tokens=len(prompt.split()),
                output_tokens=10,
                latency_ms=5,
            )

        start = time.perf_counter()
        headers = {
            "x-api-key": self.api_key,
            "anthropic-version": "2023-06-01",
            "content-type": "application/json",
        }
        payload: dict[str, Any] = {
            "model": self.model,
            "max_tokens": MAX_OUTPUT_TOKENS,
            "temperature": temperature,
            "messages": [{"role": "user", "content": prompt}],
        }
        if system:
            payload["system"] = system

        def parse(data: Any) -> _ParsedAnswer:
            # Both "cut" reasons: https://platform.claude.com/docs/en/build-with-claude/handling-stop-reasons
            return _parsed_answer(
                lambda: data["content"][0]["text"],
                data.get("stop_reason"),
                cut=("max_tokens", "model_context_window_exceeded"),
                normal=("end_turn", "stop_sequence"),
            )

        answer = await self._post_json(
            "https://api.anthropic.com/v1/messages", headers=headers, payload=payload, parse=parse
        )
        return AIResponse(
            text=answer.text,
            truncated=answer.truncated,
            model=self.model,
            provider="claude",
            latency_ms=int((time.perf_counter() - start) * 1000),
        )


class OpenAIProvider(_HTTPProvider):
    """OpenAI AI Provider implementation."""

    provider_name = "openai"

    def __init__(
        self,
        api_key: str | None = None,
        model: str = "gpt-4o-mini",
        seed: int | None = None,
        **http_options: Any,
    ):
        super().__init__(**http_options)
        self.api_key = settings.openai_api_key if api_key is None else api_key
        self.model = model
        # Optional best-effort sampling seed. None sends no seed, as before.
        self.seed = seed

    async def generate(self, prompt: str, system: str | None = None, temperature: float = 0.0) -> AIResponse:
        if not self.api_key:
            return AIResponse(
                text="[OpenAI Mock]: API key not configured. Returning deterministic response.",
                model=self.model,
                provider="openai",
                input_tokens=len(prompt.split()),
                output_tokens=10,
                latency_ms=5,
            )

        start = time.perf_counter()
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        messages = []
        if system:
            messages.append({"role": "system", "content": system})
        messages.append({"role": "user", "content": prompt})

        payload: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "temperature": temperature,
            "max_completion_tokens": MAX_OUTPUT_TOKENS,
        }
        if self.seed is not None:
            payload["seed"] = self.seed

        def parse(data: Any) -> _ParsedAnswer:
            choice = data["choices"][0]
            return _parsed_answer(
                lambda: choice["message"]["content"], choice.get("finish_reason"), cut=("length",), normal=("stop",)
            )

        answer = await self._post_json(
            "https://api.openai.com/v1/chat/completions", headers=headers, payload=payload, parse=parse
        )
        return AIResponse(
            text=answer.text,
            truncated=answer.truncated,
            model=self.model,
            provider="openai",
            latency_ms=int((time.perf_counter() - start) * 1000),
        )


# --- Real embeddings (gap review M12) -----------------------------------------
DEFAULT_GEMINI_EMBEDDING_MODEL = "gemini-embedding-001"
# batchEmbedContents accepts up to 100 requests per call.
GEMINI_EMBED_BATCH_SIZE = 100
# 768 is one of the sizes Google recommends for gemini-embedding-001 (default 3072);
# it keeps responses small. Cosine similarity does not need normalised vectors.
GEMINI_EMBED_DIMENSIONS = 768
EMBED_CONNECT_TIMEOUT_S = 3.0
EMBED_READ_TIMEOUT_S = 15.0
EMBED_MAX_RETRIES = 1
# Inputs over 2048 tokens are rejected; cut long texts well below that.
_EMBED_MAX_CHARS = 6000
_MODEL_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9.\-]{0,80}$")
GEMINI_EMBED_TASK_TYPES = frozenset(
    {
        "RETRIEVAL_QUERY",
        "RETRIEVAL_DOCUMENT",
        "SEMANTIC_SIMILARITY",
        "CLASSIFICATION",
        "CLUSTERING",
        "QUESTION_ANSWERING",
        "FACT_VERIFICATION",
        "CODE_RETRIEVAL_QUERY",
    }
)


class GeminiEmbeddingProvider(EmbeddingProvider):
    """Real embeddings from the Gemini API (``batchEmbedContents``), synchronous like ``embed``.

    Texts are sent in batches of ``batch_size`` (one HTTP call per batch), each with an
    optional task type (for example ``RETRIEVAL_DOCUMENT`` for the corpus and
    ``RETRIEVAL_QUERY`` for questions). Timeouts are small and retries few, because a
    caller that cannot get real embeddings is expected to fall back to
    MockEmbeddingProvider rather than wait. Every failure raises
    ProviderUnavailableError (reason ``timeout``, ``transport_error``, ``rate_limited``,
    ``upstream_error``, ``rejected`` or ``malformed_response``); its message never holds
    the texts, the URL or the key. ``http_calls`` and ``texts_embedded`` count the work
    done, so a caller can log it against the free-tier quota.

    Not used by the app: only the opt-in live evaluation builds it.
    """

    provider_name = "gemini-embedding"

    def __init__(
        self,
        api_key: str | None = None,
        model: str | None = None,
        *,
        task_type: str | None = None,
        output_dimensionality: int | None = GEMINI_EMBED_DIMENSIONS,
        batch_size: int = GEMINI_EMBED_BATCH_SIZE,
        transport: httpx.BaseTransport | None = None,
        connect_timeout_s: float = EMBED_CONNECT_TIMEOUT_S,
        read_timeout_s: float = EMBED_READ_TIMEOUT_S,
        max_retries: int = EMBED_MAX_RETRIES,
        backoff_base_s: float = BACKOFF_BASE_S,
        sleep: Callable[[float], Any] | None = None,
    ):
        self.api_key = settings.gemini_api_key if api_key is None else api_key
        if not self.api_key:
            raise ValueError("GeminiEmbeddingProvider needs a Gemini API key")
        self.model = (model or DEFAULT_GEMINI_EMBEDDING_MODEL).strip()
        if not _MODEL_NAME_RE.match(self.model):
            raise ValueError("Gemini embedding model name must be lower-case letters, digits, '.' or '-'")
        if task_type is not None and task_type not in GEMINI_EMBED_TASK_TYPES:
            raise ValueError(f"Unknown Gemini embedding task type: {task_type}")
        if not 1 <= batch_size <= GEMINI_EMBED_BATCH_SIZE:
            raise ValueError(f"batch_size must be from 1 to {GEMINI_EMBED_BATCH_SIZE}")
        self.task_type = task_type
        self.output_dimensionality = output_dimensionality
        self.batch_size = batch_size
        self._transport = transport
        self.connect_timeout_s = connect_timeout_s
        self.read_timeout_s = read_timeout_s
        self.max_retries = max(0, max_retries)
        self.backoff_base_s = max(0.0, backoff_base_s)
        self._sleep = sleep or time.sleep
        self.http_calls = 0
        self.texts_embedded = 0

    def embed(self, texts: list[str], task_type: str | None = None) -> list[list[float]]:
        return self.embed_tasks([(text, task_type or self.task_type) for text in texts])

    def embed_tasks(self, items: list[tuple[str, str | None]]) -> list[list[float]]:
        """Embed (text, task type) pairs; task types may differ within one batch."""
        for _, task in items:
            if task is not None and task not in GEMINI_EMBED_TASK_TYPES:
                raise ValueError(f"Unknown Gemini embedding task type: {task}")
        vectors: list[list[float]] = []
        if not items:
            return vectors
        timeout = httpx.Timeout(self.read_timeout_s, connect=self.connect_timeout_s)
        client_kwargs: dict[str, Any] = {"timeout": timeout}
        if self._transport is not None:
            client_kwargs["transport"] = self._transport
        with httpx.Client(**client_kwargs) as client:
            for start in range(0, len(items), self.batch_size):
                vectors.extend(self._embed_batch(client, items[start : start + self.batch_size]))
        return vectors

    def _request(self, text: str, task_type: str | None) -> dict[str, Any]:
        request: dict[str, Any] = {
            "model": f"models/{self.model}",
            "content": {"parts": [{"text": text[:_EMBED_MAX_CHARS] or " "}]},
        }
        if task_type:
            request["taskType"] = task_type
        if self.output_dimensionality:
            request["outputDimensionality"] = self.output_dimensionality
        return request

    def _embed_batch(self, client: httpx.Client, batch: list[tuple[str, str | None]]) -> list[list[float]]:
        # The key travels in a header, never in the URL.
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{self.model}:batchEmbedContents"
        headers = {"x-goog-api-key": self.api_key, "content-type": "application/json"}
        payload = {"requests": [self._request(text, task) for text, task in batch]}
        attempt = 0
        while True:
            attempt += 1
            self.http_calls += 1
            response: httpx.Response | None = None
            try:
                response = client.post(url, headers=headers, json=payload)
            except httpx.TimeoutException:
                error = ProviderUnavailableError(self.provider_name, "timeout", attempts=attempt)
            except httpx.HTTPError:
                error = ProviderUnavailableError(self.provider_name, "transport_error", attempts=attempt)
            else:
                status = response.status_code
                if status < 400:
                    vectors = self._parse(response, len(batch), attempt)
                    self.texts_embedded += len(batch)
                    return vectors
                if status == 429:
                    reason = "rate_limited"
                elif status in RETRYABLE_STATUS:
                    reason = "upstream_error"
                else:
                    reason = "rejected"
                error = ProviderUnavailableError(self.provider_name, reason, status_code=status, attempts=attempt)
            # Never log the texts, the response body, the URL or the key.
            logger.warning(
                "Embedding provider %s attempt %d failed: %s (status=%s)",
                self.provider_name,
                attempt,
                error.reason,
                error.status_code,
            )
            if not error.retryable or attempt > self.max_retries:
                raise error from None
            delay = self.backoff_base_s * (2 ** (attempt - 1))
            if response is not None:
                retry_after = _retry_after_seconds(response)
                if retry_after is not None:
                    delay = max(delay, retry_after)
            delay = min(delay, MAX_BACKOFF_S)
            if delay:
                self._sleep(delay)

    def _parse(self, response: httpx.Response, expected: int, attempt: int) -> list[list[float]]:
        try:
            embeddings = response.json()["embeddings"]
            vectors = [[float(v) for v in item["values"]] for item in embeddings]
            if len(vectors) != expected or not vectors[0] or len({len(v) for v in vectors}) != 1:
                raise ValueError("unexpected embedding count or size")
            if not all(math.isfinite(v) for vec in vectors for v in vec):
                raise ValueError("non-finite embedding value")
        except (ValueError, KeyError, IndexError, TypeError):
            # Not retried: the same request would get the same shape.
            raise ProviderUnavailableError(
                self.provider_name,
                "malformed_response",
                status_code=response.status_code,
                attempts=attempt,
            ) from None
        return vectors


# Settings field holding each real provider's API key.
_PROVIDER_KEY_SETTINGS = {
    "gemini": "gemini_api_key",
    "claude": "anthropic_api_key",
    "openai": "openai_api_key",
}

_PROVIDER_ROLES = {
    "gemini": "Primary multimodal / LLM provider",
    "claude": "Secondary reasoning provider",
    "openai": "Secondary agent provider",
    "mock": "Isolated CI/CD & hermetic test suite fallback",
}


def active_provider_name(name: str | None = None) -> str:
    """The provider get_ai_provider() builds: ``name`` or Settings.ai_provider (AI_PROVIDER).

    Settings is the only source; os.environ is never read here. An unknown
    value means the mock (deployed environments refuse to boot with one, see
    config.validate_settings).
    """
    provider_name = (name or settings.ai_provider or "").strip().lower()
    return provider_name if provider_name in SUPPORTED_AI_PROVIDERS else "mock"


def provider_key_configured(name: str) -> bool:
    """Whether Settings holds an API key for ``name``; the mock needs none."""
    field = _PROVIDER_KEY_SETTINGS.get(name)
    return True if field is None else bool(getattr(settings, field, ""))


def provider_status() -> dict[str, Any]:
    """The one provider status, served by GET /qa/ai/providers/status.

    It agrees with get_ai_provider() (and so with GET /ai/providers): the
    active provider is live only when it is a real provider with its key set;
    a key for another provider does not make the active one live. Reports only
    whether each key is configured, never any part of it.
    """
    active = active_provider_name()
    live = active != "mock" and provider_key_configured(active)
    return {
        "active_provider": active,
        "provider_abstraction_compliant": True,
        "current_mode": "LIVE_PROVIDER" if live else "HERMETIC_OFFLINE_MOCK",
        "providers": {
            name: {"configured": provider_key_configured(name), "role": role} for name, role in _PROVIDER_ROLES.items()
        },
    }


def get_ai_provider(name: str | None = None) -> AIProvider:
    """Factory function for provider-independent model acquisition.

    The provider comes from ``name`` or Settings.ai_provider (AI_PROVIDER), the
    same value provider_status() (GET /qa/ai/providers/status) reports.
    """
    raw_name = (name or settings.ai_provider or "").strip().lower()
    provider_name = active_provider_name(name)

    if provider_name == "gemini":
        return GeminiProvider()
    elif provider_name == "claude":
        return ClaudeProvider()
    elif provider_name == "openai":
        return OpenAIProvider()
    else:
        if raw_name != "mock":
            # Deployed environments refuse to boot with an unknown provider
            # (config.validate_settings); locally it falls back to the mock.
            logger.warning("Unknown AI_PROVIDER value; using the mock provider")
        return MockAIProvider()
