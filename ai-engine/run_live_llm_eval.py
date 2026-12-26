"""Opt-in live-LLM RAG evaluation with a hard cost budget.

Runs the versioned RAG benchmark dataset (rag_dataset.py) through the same
retrieval as the hermetic benchmark, but generates answers with a real model
behind the provider abstraction (app.core.ai_provider). The per-case checks are
shared with run_rag_benchmark.py; the aggregate thresholds and the budget come
from .qa/live-llm-eval.json.

It is disabled by default: without the provider's API key it writes a
``skipped`` report and exits 0 without any network call.

Budget control: before each model call the run reserves the worst-case cost
(estimated prompt tokens + ``max_output_tokens``). If that reservation would
take spend over the budget, the run stops with status ``budget_exhausted``.
The config reserves 1024 output tokens, the cap that the Claude and OpenAI
providers send. Gemini gets a cap of 4096 (thinking tokens count towards it), so
one answer can use more than was reserved; the run therefore also stops as soon
as recorded spend passes the budget (overshoot at most one response).
Token counts are character-based estimates (the providers do not all report
usage) plus the thinking tokens that Gemini reports, so treat reported cost as an
estimate, not an invoice.

Rate limits: free API tiers (the default is Gemini's free tier) cap requests per
minute. ``min_seconds_between_calls`` paces calls per provider, and a call
rejected with HTTP 429 (rate limited) or 503 (model overloaded) is retried
``rate_limit_retries`` times after ``rate_limit_wait_seconds``. An error that
persists ends the run as ``provider_error``. ``temperature`` sets a
per-provider sampling temperature (Gemini 3 models are meant to run at 1.0;
lower values can make them loop).

Determinism: ``temperature`` is set per provider and ``seed`` is sent to the
providers whose API takes one (Gemini generationConfig.seed, OpenAI seed; the
Anthropic API has no seed). Gemini 3 models stay at temperature 1.0 because
Google advises against lower values for them, so a Gemini run is seeded but not
greedy; seeds are best effort on every provider. Each report records the
sampling settings, the model version the provider reported in its responses and
a hash of the prompt set (dataset, system prompt, retrieval k).

Thresholds: overall metric and case-pass-rate thresholds, plus per-category
case-pass-rate thresholds (``category_thresholds``, keyed by the dataset's
``domain`` or ``dimension``). A failed category names its failed cases.

History: with ``--history PATH`` the run appends a bounded entry (scores,
category pass rates, cost, model version, prompt-set hash; never answers, reasons
or keys) to a JSON history file, keeps the last ``history_max_runs`` entries and
adds a trend line (score and cost vs the previous scored run) to the summary.

LLM-as-judge: when ``judge.enabled`` is true and the run completed, the same
budgeted provider grades items of the synthetic calibration set (calibration_set.py)
and the report includes the judge's agreement with the labels over the judged
items. Reported, not gated. ``judge.mode`` (or ``--judge-mode``) chooses how much:
``borderline`` (default) grades only items the deterministic scorers cannot settle,
at most ``judge.max_calls_nightly`` of them in a fixed order; ``full`` grades the
whole set (the weekly run); ``off`` makes no judge call. A judge call still
rate-limited (HTTP 429/503) after the retries ends the judge pass early with the
remaining items marked skipped; it never changes the run's status.

Embeddings (gap review M12): when GEMINI_API_KEY is set, real Gemini embeddings
(GeminiEmbeddingProvider, model GEMINI_EMBEDDING_MODEL, default gemini-embedding-001) are
used whatever the answering provider. ``gated_retrieval_embedder`` in the config decides
which retrieval the gates score: ``mock`` (default, what the deployed pipeline uses) with
real embeddings for a reported, not gated, shadow retrieval; or ``real`` (see
embedding_eval.py and docs/LLM_EVAL.md). The corpus, the questions and
the reference answers are embedded once, up front, in batched calls; the answers and
their claims once more after the cases, for the embedding metrics
(``reference_similarity``, ``embedding_groundedness``; reported, not gated). An HTTP
429, 503, timeout or any other embedding error falls back to the hashed-term mock
embedder and is recorded (``metadata.embedding_provider``,
``metadata.embedding_fallback_reason``); it never fails the run. Embedding HTTP calls
are counted in ``usage.embedding_http_calls``. LIVE_LLM_EVAL_EMBEDDINGS=mock keeps the
mock embedder; LIVE_LLM_EVAL_EMBEDDING_MIN_SCORE sets the retrieval similarity floor
used with real embeddings (see embedding_eval.py).

Exit codes: 0 passed or skipped, 1 failed / budget exhausted / provider error,
2 configuration error.

Environment overrides: LIVE_LLM_EVAL_PROVIDER, LIVE_LLM_EVAL_MODEL,
LIVE_LLM_EVAL_BUDGET_USD, LIVE_LLM_EVAL_EMBEDDINGS, LIVE_LLM_EVAL_EMBEDDING_MIN_SCORE,
GEMINI_EMBEDDING_MODEL.
"""

from __future__ import annotations

import argparse
import asyncio
import dataclasses
import hashlib
import json
import logging
import math
import os
import re
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple

import httpx

ROOT = Path(__file__).resolve().parent.parent
for entry in (ROOT, ROOT / "backend", ROOT / "ai-engine", ROOT / "qa-engine"):
    if str(entry) not in sys.path:
        sys.path.insert(0, str(entry))

from app.core.ai_provider import (  # noqa: E402
    DEFAULT_GEMINI_EMBEDDING_MODEL,
    AIProvider,
    AIResponse,
    ClaudeProvider,
    EmbeddingProvider,
    GeminiEmbeddingProvider,
    GeminiProvider,
    OpenAIProvider,
)
from calibration_set import calibration_set  # noqa: E402
from domain_registry import domain_registry  # noqa: E402
from embedding_eval import (  # noqa: E402
    GATED_EMBEDDER_CHOICES,
    GATED_EMBEDDER_MOCK,
    MOCK_EMBEDDING_NAME,
    EmbeddingRun,
)
from evaluation import aggregate_rag_benchmark  # noqa: E402
from llm_guardrails import DEFAULT_RAG_SYSTEM_PROMPT  # noqa: E402
from llm_judge import (  # noqa: E402
    JUDGE_BORDERLINE,
    JUDGE_FULL,
    JUDGE_MODES,
    JUDGE_OFF,
    LLMJudge,
    borderline_items,
    summarize_verdicts,
)
from rag_dataset import get_evaluation_dataset  # noqa: E402
from run_rag_benchmark import (  # noqa: E402
    METRIC_METHODS,
    RETRIEVAL_K,
    case_domain,
    is_pipeline_refusal,
    query_case,
    score_case,
)

logger = logging.getLogger("qahub.llm_eval")

DEFAULT_CONFIG = ROOT / ".qa" / "live-llm-eval.json"
SUPPORTED_SCHEMA = 1
HISTORY_SCHEMA = 1
DEFAULT_HISTORY_MAX_RUNS = 30
DEFAULT_JUDGE_MAX_CALLS = 5
NOT_REPORTED = "not_reported"
# Dataset fields a category threshold may group cases by.
CATEGORY_GROUPS = ("domain", "dimension")
# Providers whose API accepts a sampling seed (best effort on both).
SEED_SUPPORTED_PROVIDERS = frozenset({"gemini", "openai"})
_MAX_SEED = 2**31 - 1
_MAX_VERSION_CHARS = 100


class _RecordsModelVersion:
    """Keeps the model version and thinking tokens the provider reports in each response body.

    Gemini answers with ``modelVersion`` and Anthropic/OpenAI with ``model``: the
    exact snapshot that served the call, which can differ from the configured alias.
    That field and Gemini's thinking token count are read; the rest of the body is
    left to the provider.
    """

    reported_model_version: Optional[str] = None
    # Thinking tokens of the last answer (Gemini usageMetadata.thoughtsTokenCount). Google bills
    # them as output tokens, but they are not in the answer text.
    # https://ai.google.dev/api/generate-content and https://ai.google.dev/gemini-api/docs/thinking
    reported_thinking_tokens: int = 0

    async def _post_json(self, url, *, headers, payload, parse):  # type: ignore[no-untyped-def]
        def parse_and_record(data: Any) -> str:
            self.reported_thinking_tokens = 0
            if isinstance(data, dict):
                usage = data.get("usageMetadata")
                thinking = usage.get("thoughtsTokenCount") if isinstance(usage, dict) else None
                if type(thinking) is int and thinking > 0:
                    self.reported_thinking_tokens = thinking
                version = data.get("modelVersion") or data.get("model")
                if isinstance(version, str) and version.strip():
                    self.reported_model_version = _safe_detail(version)[:_MAX_VERSION_CHARS]
            return parse(data)

        return await super()._post_json(url, headers=headers, payload=payload, parse=parse_and_record)  # type: ignore[misc]


class LiveGeminiProvider(_RecordsModelVersion, GeminiProvider):
    pass


class LiveClaudeProvider(_RecordsModelVersion, ClaudeProvider):
    pass


class LiveOpenAIProvider(_RecordsModelVersion, OpenAIProvider):
    pass


PROVIDER_CLASSES: Dict[str, Callable[..., AIProvider]] = {
    "claude": LiveClaudeProvider,
    "gemini": LiveGeminiProvider,
    "openai": LiveOpenAIProvider,
}
# Providers that turn failures into answer text instead of raising.
_ERROR_TEXT = re.compile(r"^\[(Gemini|Claude|OpenAI)[^\]]*(Error|Mock)[^\]]*\]")
_RETRYABLE_STATUS = (429, 503)
_RETRYABLE_TEXT = re.compile(r"^\[(Gemini|Claude|OpenAI)[^\]]*Error (429|503)\]")
METRICS = ("groundedness", "context_relevance", "citation_accuracy", "truthful_refusal")
# Reported in the summary but never gated (no thresholds in .qa/live-llm-eval.json).
REPORTED_METRICS = (
    "fact_recall",
    "reference_similarity",
    "retrieval_recall_at_k",
    "retrieval_mrr",
    "term_groundedness",
    "embedding_groundedness",
    "hallucination_rate",
)
LIVE_METRIC_METHODS = {
    **METRIC_METHODS,
    "reference_similarity": "embedding_cosine_answer_vs_reference_answer",
    "embedding_groundedness": "mean_best_retrieved_chunk_embedding_similarity_per_claim",
}
# Embeddings: "gemini" (default; used only when GEMINI_API_KEY is set) or "mock".
EMBEDDINGS_ENV = "LIVE_LLM_EVAL_EMBEDDINGS"
EMBEDDING_MIN_SCORE_ENV = "LIVE_LLM_EVAL_EMBEDDING_MIN_SCORE"
EMBEDDING_KEY_ENV = "GEMINI_API_KEY"
EMBEDDING_MODEL_ENV = "GEMINI_EMBEDDING_MODEL"
EMBEDDING_CHOICES = ("gemini", "mock")
# HTTP layer for GeminiEmbeddingProvider; None is the real network. Tests put a fake here.
EMBEDDING_HTTP_TRANSPORT: Optional[httpx.BaseTransport] = None

STATUS_PASSED = "passed"
STATUS_FAILED = "failed"
STATUS_SKIPPED = "skipped"
STATUS_BUDGET = "budget_exhausted"
STATUS_ERROR = "provider_error"


class ConfigError(ValueError):
    """The evaluation cannot be configured safely."""


class BudgetExhausted(RuntimeError):
    """The next call's worst-case cost would exceed the budget."""


class ProviderCallError(RuntimeError):
    """A model call failed. Messages never include request URLs or keys."""


class RateLimitedError(ProviderCallError):
    """The provider still answered HTTP 429/503 after every retry."""


_KEY_LIKE = re.compile(r"(sk-[A-Za-z0-9_\-]{8,}|AIza[0-9A-Za-z_\-]{20,})")
_URL = re.compile(r"https?://\S+")
_MAX_ERROR_DETAIL_CHARS = 200


def _safe_detail(text: str) -> str:
    """Collapse whitespace, redact URLs and key-like strings, and bound length."""
    detail = _URL.sub("[URL]", " ".join(str(text).split()))
    detail = _KEY_LIKE.sub("[REDACTED]", detail)
    if len(detail) > _MAX_ERROR_DETAIL_CHARS:
        detail = detail[: _MAX_ERROR_DETAIL_CHARS - 3] + "..."
    return detail


def _http_error_detail(response: httpx.Response) -> str:
    """Return the provider's error type and message, redacted and shortened.

    Anthropic, OpenAI and Gemini all answer with {"error": {...}}. Without this
    detail a 400 cannot be told apart (bad request vs. account problem such as
    billing). The request URL is never included, and key-like strings are
    redacted in case a provider echoes one back. Any other body shape gives "".
    """
    try:
        payload = response.json()
    except ValueError:
        return ""
    error = payload.get("error") if isinstance(payload, dict) else None
    if not isinstance(error, dict):
        return ""
    kind = error.get("type") or error.get("status") or ""
    message = str(error.get("message") or "")
    return _safe_detail(": ".join(part for part in (str(kind), message) if part))


@dataclass
class RunSettings:
    provider: str
    model: str
    provider_env_var: str
    input_price: float
    output_price: float
    budget_usd: float
    max_cases: int
    max_output_tokens: int
    chars_per_token: float
    thresholds: Dict[str, float]
    min_seconds_between_calls: float = 0.0
    rate_limit_retries: int = 0
    rate_limit_wait_seconds: float = 0.0
    temperature: Optional[float] = None
    seed: Optional[int] = None
    category_thresholds: Dict[str, Dict[str, float]] = field(default_factory=dict)
    history_max_runs: int = DEFAULT_HISTORY_MAX_RUNS
    judge_enabled: bool = False
    judge_mode: str = JUDGE_OFF
    judge_max_calls: int = DEFAULT_JUDGE_MAX_CALLS
    gated_retrieval_embedder: str = GATED_EMBEDDER_MOCK

    @property
    def seed_sent(self) -> bool:
        return self.seed is not None and self.provider in SEED_SUPPORTED_PROVIDERS


def _load_category_thresholds(raw: Any) -> Dict[str, Dict[str, float]]:
    """Validate category_thresholds against the categories the dataset really has."""
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ConfigError("category_thresholds must map domain/dimension to {category: min_case_pass_rate}")
    dataset = get_evaluation_dataset()
    result: Dict[str, Dict[str, float]] = {}
    for group, limits in raw.items():
        if group not in CATEGORY_GROUPS:
            raise ConfigError(f"Unknown category group '{group}'; expected one of {list(CATEGORY_GROUPS)}")
        if not isinstance(limits, dict):
            raise ConfigError(f"category_thresholds.{group} must map category names to a pass rate")
        known = {getattr(case, group) for case in dataset}
        unknown = sorted(set(limits) - known)
        if unknown:
            raise ConfigError(f"category_thresholds.{group} names categories not in the dataset: {unknown}")
        parsed: Dict[str, float] = {}
        for name, value in limits.items():
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= value <= 1:
                raise ConfigError(f"category_thresholds.{group}.{name} must be a number from 0 to 1")
            parsed[name] = float(value)
        result[group] = parsed
    return result


def _load_judge(raw: Any, override: Optional[str]) -> Tuple[bool, str, int]:
    """(enabled, mode, max calls in borderline mode) from config ``judge`` and --judge-mode.

    {"enabled": true} alone still works and means borderline mode. The CLI flag wins
    over the config, in both directions: ``--judge-mode full`` runs the judge even
    when the config disables it, ``--judge-mode off`` turns it off.
    """
    if raw is None:
        raw = {}
    if not isinstance(raw, dict) or not isinstance(raw.get("enabled", False), bool):
        raise ConfigError("judge must be an object with a true/false 'enabled'")
    mode = raw.get("mode", JUDGE_BORDERLINE)
    if mode not in (JUDGE_BORDERLINE, JUDGE_FULL):
        raise ConfigError(f"judge.mode must be '{JUDGE_BORDERLINE}' or '{JUDGE_FULL}'")
    max_calls = raw.get("max_calls_nightly", DEFAULT_JUDGE_MAX_CALLS)
    if isinstance(max_calls, bool) or not isinstance(max_calls, int) or not 0 <= max_calls <= 50:
        raise ConfigError("judge.max_calls_nightly must be a whole number from 0 to 50")
    enabled = raw.get("enabled", False)
    if override is not None:
        if override not in JUDGE_MODES:
            raise ConfigError(f"--judge-mode must be one of {list(JUDGE_MODES)}")
        enabled, mode = override != JUDGE_OFF, override
    return enabled, (mode if enabled else JUDGE_OFF), max_calls


def load_settings(config_path: Path, env: Dict[str, str], judge_mode: Optional[str] = None) -> RunSettings:
    try:
        config = json.loads(Path(config_path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as err:
        raise ConfigError(f"Cannot read {config_path}: {err}") from err
    if config.get("schema_version") != SUPPORTED_SCHEMA:
        raise ConfigError(f"Unsupported schema_version in {config_path}")

    provider = (env.get("LIVE_LLM_EVAL_PROVIDER") or config["default_provider"]).strip().lower()
    if provider not in PROVIDER_CLASSES:
        raise ConfigError(f"Unknown provider '{provider}'; expected one of {sorted(PROVIDER_CLASSES)}")
    model = (env.get("LIVE_LLM_EVAL_MODEL") or config["default_models"].get(provider, "")).strip()
    if not model:
        raise ConfigError(f"No model configured for provider '{provider}'")
    price = config.get("pricing_usd_per_million_tokens", {}).get(model)
    if not price:
        raise ConfigError(
            f"No price configured for model '{model}': add it to pricing_usd_per_million_tokens "
            "so the budget can be enforced"
        )
    try:
        budget = float(env.get("LIVE_LLM_EVAL_BUDGET_USD") or config["budget_usd"])
    except ValueError as err:
        raise ConfigError("LIVE_LLM_EVAL_BUDGET_USD must be a number") from err
    if not 0 < budget <= 10:
        raise ConfigError("budget_usd must be greater than 0 and at most 10 USD per run")
    thresholds = config.get("thresholds", {})
    unknown = set(thresholds) - set(METRICS) - {"min_case_pass_rate"}
    if unknown:
        raise ConfigError(f"Unknown thresholds: {sorted(unknown)}")
    try:
        min_interval = float(config.get("min_seconds_between_calls", {}).get(provider, 0))
        retries = config.get("rate_limit_retries", 0)
        retry_wait = float(config.get("rate_limit_wait_seconds", 0))
        temperature = config.get("temperature", {}).get(provider)
        temperature = None if temperature is None else float(temperature)
    except (AttributeError, TypeError, ValueError) as err:
        raise ConfigError(f"Invalid rate-limit or temperature settings in {config_path}: {err}") from err
    if isinstance(retries, bool) or not isinstance(retries, int):
        raise ConfigError("rate_limit_retries must be a whole number")
    if not (0 <= min_interval <= 60 and 0 <= retries <= 5 and 0 <= retry_wait <= 120):
        raise ConfigError(
            "Rate-limit settings out of range: min_seconds_between_calls 0-60, "
            "rate_limit_retries 0-5, rate_limit_wait_seconds 0-120"
        )
    if temperature is not None and not 0 <= temperature <= 2:
        raise ConfigError("temperature must be between 0 and 2")
    seed = config.get("seed")
    if seed is not None and (isinstance(seed, bool) or not isinstance(seed, int) or not 0 <= seed <= _MAX_SEED):
        raise ConfigError(f"seed must be a whole number from 0 to {_MAX_SEED}, or null")
    history_max_runs = config.get("history_max_runs", DEFAULT_HISTORY_MAX_RUNS)
    if isinstance(history_max_runs, bool) or not isinstance(history_max_runs, int) or not 1 <= history_max_runs <= 365:
        raise ConfigError("history_max_runs must be a whole number from 1 to 365")
    judge_enabled, judge_mode_set, judge_max_calls = _load_judge(config.get("judge"), judge_mode)
    gated_embedder = config.get("gated_retrieval_embedder", GATED_EMBEDDER_MOCK)
    if gated_embedder not in GATED_EMBEDDER_CHOICES:
        raise ConfigError(f"gated_retrieval_embedder must be one of {list(GATED_EMBEDDER_CHOICES)}")
    return RunSettings(
        provider=provider,
        model=model,
        provider_env_var=config["provider_env_vars"][provider],
        input_price=float(price["input"]),
        output_price=float(price["output"]),
        budget_usd=budget,
        max_cases=int(config.get("max_cases", 50)),
        max_output_tokens=int(config.get("max_output_tokens", 1024)),
        chars_per_token=float(config.get("chars_per_token_estimate", 3)),
        thresholds={k: float(v) for k, v in thresholds.items()},
        min_seconds_between_calls=min_interval,
        rate_limit_retries=retries,
        rate_limit_wait_seconds=retry_wait,
        temperature=temperature,
        seed=seed,
        category_thresholds=_load_category_thresholds(config.get("category_thresholds")),
        history_max_runs=history_max_runs,
        judge_enabled=judge_enabled,
        judge_mode=judge_mode_set,
        judge_max_calls=judge_max_calls,
        gated_retrieval_embedder=gated_embedder,
    )


def prompt_set_hash(cases: List[Any]) -> str:
    """Hash of what the model is asked: the cases, the system prompt and retrieval k.

    Two runs with the same hash sent the same questions under the same instructions,
    so a score change between them comes from the model (or retrieval corpus), not
    from an edited dataset or prompt.
    """
    material = {
        "cases": [dataclasses.asdict(case) for case in cases],
        "system_prompt": DEFAULT_RAG_SYSTEM_PROMPT,
        "retrieval_k": RETRIEVAL_K,
    }
    digest = hashlib.sha256(json.dumps(material, sort_keys=True, default=str).encode("utf-8"))
    return "sha256:" + digest.hexdigest()


@dataclass
class BudgetedProvider(AIProvider):
    """Wraps a live provider: enforces the budget and records every call."""

    inner: AIProvider
    settings: RunSettings
    spent_usd: float = 0.0
    calls: List[Dict[str, Any]] = field(default_factory=list)
    is_mock: bool = False
    rate_limit_retries_used: int = 0
    model_versions: List[str] = field(default_factory=list)
    sleep: Callable[[float], Awaitable[Any]] = asyncio.sleep
    clock: Callable[[], float] = time.monotonic
    _last_call_at: Optional[float] = None

    @property
    def model_name(self) -> str:
        return self.settings.model

    @property
    def provider(self) -> str:
        return self.settings.provider

    def estimate_tokens(self, text: str) -> int:
        return math.ceil(len(text) / self.settings.chars_per_token) + 1 if text else 0

    def cost(self, input_tokens: int, output_tokens: int) -> float:
        return (input_tokens * self.settings.input_price + output_tokens * self.settings.output_price) / 1_000_000

    async def generate(self, prompt: str, system: Optional[str] = None, temperature: float = 0.0) -> AIResponse:
        input_tokens = self.estimate_tokens(prompt) + self.estimate_tokens(system or "")
        reservation = self.cost(input_tokens, self.settings.max_output_tokens)
        if self.spent_usd + reservation > self.settings.budget_usd:
            raise BudgetExhausted(
                f"Next call needs up to ${reservation:.6f}; spent ${self.spent_usd:.6f} "
                f"of ${self.settings.budget_usd:.2f}"
            )
        if self.settings.temperature is not None:
            temperature = self.settings.temperature
        for attempt in range(self.settings.rate_limit_retries + 1):
            await self._pace()
            started = time.perf_counter()
            try:
                response = await self.inner.generate(prompt, system=system, temperature=temperature)
            except httpx.HTTPStatusError as err:
                if err.response.status_code in _RETRYABLE_STATUS and attempt < self.settings.rate_limit_retries:
                    await self._wait_after_rate_limit()
                    continue
                detail = _http_error_detail(err.response)
                suffix = f" ({detail})" if detail else ""
                error = RateLimitedError if err.response.status_code in _RETRYABLE_STATUS else ProviderCallError
                raise error(f"HTTP {err.response.status_code} from {self.provider}{suffix}") from None
            except httpx.HTTPError as err:
                raise ProviderCallError(f"{type(err).__name__} calling {self.provider}") from None
            except (KeyError, IndexError, TypeError, ValueError) as err:
                # The provider could not parse the model's response (for example a
                # content block it does not expect). Report it instead of crashing.
                raise ProviderCallError(
                    f"Unexpected response shape from {self.provider} ({type(err).__name__})"
                ) from None
            if _RETRYABLE_TEXT.match(response.text or "") and attempt < self.settings.rate_limit_retries:
                # Gemini returns HTTP errors as text instead of raising.
                await self._wait_after_rate_limit()
                continue
            break
        latency_ms = int((time.perf_counter() - started) * 1000)
        marker = _ERROR_TEXT.match(response.text or "")
        if marker:
            # Providers that return an error marker instead of raising (Gemini)
            # put the provider's error body after it; keep it, made safe.
            rest = _safe_detail((response.text or "")[marker.end() :].lstrip(": "))
            suffix = f" {rest}" if rest else ""
            error = RateLimitedError if _RETRYABLE_TEXT.match(response.text or "") else ProviderCallError
            raise error(f"Provider returned an error response: {marker.group(0)}{suffix}")
        version = getattr(self.inner, "reported_model_version", None)
        if isinstance(version, str) and version and version not in self.model_versions:
            self.model_versions.append(version)
        output_tokens = self.estimate_tokens(response.text or "") + getattr(self.inner, "reported_thinking_tokens", 0)
        call_cost = self.cost(input_tokens, output_tokens)
        self.spent_usd += call_cost
        self.calls.append(
            {
                "latency_ms": latency_ms,
                "input_tokens_est": input_tokens,
                "output_tokens_est": output_tokens,
                "cost_usd_est": round(call_cost, 6),
            }
        )
        if self.spent_usd > self.settings.budget_usd:
            # Only possible when a provider does not cap output at
            # max_output_tokens; stop so the overshoot is at most one response.
            raise BudgetExhausted(
                f"Last response took spend to ${self.spent_usd:.6f}, over the ${self.settings.budget_usd:.2f} budget"
            )
        return response

    async def _pace(self) -> None:
        """Keep at least min_seconds_between_calls between call starts."""
        interval = self.settings.min_seconds_between_calls
        if interval > 0 and self._last_call_at is not None:
            wait = self._last_call_at + interval - self.clock()
            if wait > 0:
                await self.sleep(wait)
        self._last_call_at = self.clock()

    async def _wait_after_rate_limit(self) -> None:
        self.rate_limit_retries_used += 1
        await self.sleep(self.settings.rate_limit_wait_seconds)


def _percentile(values: List[int], pct: float) -> Optional[int]:
    if not values:
        return None
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, math.ceil(pct * len(ordered)) - 1)]


def _base_report(settings: Optional[RunSettings], status: str, reason: str) -> Dict[str, Any]:
    return {
        "status": status,
        "reason": reason,
        "provider": settings.provider if settings else None,
        "model": settings.model if settings else None,
        "budget_usd": settings.budget_usd if settings else None,
        "metadata": {
            "mode": "LIVE_LLM_OPT_IN",
            "dataset": "RAG_EVALUATION_DATASET",
            "revision": os.environ.get("GITHUB_SHA", "local-unresolved"),
            "run_id": os.environ.get("GITHUB_RUN_ID", "local"),
            "evaluated_at": datetime.now(timezone.utc).isoformat(),
            "cost_is_estimate": True,
            # Overwritten by a completed run with the embedder it really used (real
            # Gemini embeddings or, after a fallback, the hashed-term mock).
            "embedding_provider": MOCK_EMBEDDING_NAME,
            "embedding_fallback_reason": None,
            "metric_methods": LIVE_METRIC_METHODS,
            "sampling": {
                "temperature": settings.temperature if settings else None,
                "seed": settings.seed if settings and settings.seed_sent else None,
                "seed_supported": bool(settings and settings.provider in SEED_SUPPORTED_PROVIDERS),
            },
        },
    }


async def run_live_eval(
    settings: RunSettings,
    provider: AIProvider,
    dataset: Optional[list] = None,
    embedding_provider: Optional[EmbeddingProvider] = None,
    embedding_min_score: Optional[float] = None,
) -> Dict[str, Any]:
    """Run the cases. ``embedding_provider`` None retrieves with the hashed-term mock."""
    budgeted = BudgetedProvider(inner=provider, settings=settings)
    cases = list(dataset if dataset is not None else get_evaluation_dataset())[: settings.max_cases]
    if not cases:
        raise ConfigError("Evaluation dataset is empty")
    embeddings = EmbeddingRun(
        embedding_provider, min_score=embedding_min_score, gated_embedder=settings.gated_retrieval_embedder
    )
    pipeline = embeddings.build_pipeline(budgeted, cases, domain_registry)

    evaluations, case_reports = [], []
    run_cases, results, refusals = [], [], []
    status, reason = STATUS_PASSED, ""
    for case in cases:
        try:
            result = await query_case(pipeline, case, min_score=embeddings.min_score)
        except BudgetExhausted as err:
            status, reason = STATUS_BUDGET, str(err)
            break
        except ProviderCallError as err:
            status, reason = STATUS_ERROR, f"{case.id}: {err}"
            break
        case_evals, case_report = score_case(case, result)
        # Best similarity of any chunk, even below the floor: the data to calibrate it.
        top = pipeline.retrieve(case.query, k=1, min_score=-1.0, domain=case_domain(case))
        case_report["top_similarity"] = top[0][1] if top else None
        case_report["expected_refusal"] = bool(case.expected_refusal)
        case_report["refused"] = is_pipeline_refusal(result)
        evaluations.append(case_evals)
        case_reports.append(case_report)
        run_cases.append(case)
        results.append(result)
        refusals.append(is_pipeline_refusal(result))
    embeddings.score(run_cases, results, refusals, evaluations, case_reports)
    shadow = embeddings.shadow_retrieval(run_cases, case_reports)
    logger.info(
        "Embeddings: %s, %d HTTP calls, %d texts embedded",
        embeddings.retrieval_provider,
        embeddings.http_calls,
        embeddings.texts_embedded,
    )

    not_run = [c.id for c in cases[len(case_reports) :]]
    metrics = aggregate_rag_benchmark(evaluations) if evaluations else {}
    passed_cases = sum(1 for c in case_reports if c["passed"])
    pass_rate = round(passed_cases / len(cases), 4)
    threshold_results = {
        name: {"threshold": limit, "actual": metrics.get(name), "passed": metrics.get(name, 0) >= limit}
        for name, limit in settings.thresholds.items()
        if name in METRICS
    }
    min_rate = settings.thresholds.get("min_case_pass_rate", 1.0)
    threshold_results["case_pass_rate"] = {"threshold": min_rate, "actual": pass_rate, "passed": pass_rate >= min_rate}
    category_results = _category_results(cases, case_reports, settings.category_thresholds)
    for group, categories in category_results.items():
        for name, result in categories.items():
            if result["threshold"] is not None:
                threshold_results[f"{group}:{name}"] = {
                    "threshold": result["threshold"],
                    "actual": result["pass_rate"],
                    "passed": result["passed_threshold"],
                }

    if status == STATUS_PASSED and not all(t["passed"] for t in threshold_results.values()):
        status, reason = STATUS_FAILED, _threshold_failure_message(threshold_results, category_results)

    judge_report = None
    if settings.judge_enabled and status in (STATUS_PASSED, STATUS_FAILED):
        judge_report = await _run_judge(budgeted)

    latencies = [c["latency_ms"] for c in budgeted.calls]
    report = _base_report(settings, status, reason or "All thresholds met")
    report["metadata"]["prompt_set_hash"] = prompt_set_hash(cases)
    report["metadata"].update(embeddings.metadata())
    report["metadata"]["model_version_reported"] = ", ".join(budgeted.model_versions) or NOT_REPORTED
    report.update(
        {
            "total_cases": len(cases),
            "evaluated_cases": len(case_reports),
            "passed_cases": passed_cases,
            "not_run_cases": not_run,
            "metrics": metrics,
            "thresholds": threshold_results,
            "categories": category_results,
            "usage": {
                "model_calls": len(budgeted.calls),
                "input_tokens_est": sum(c["input_tokens_est"] for c in budgeted.calls),
                "output_tokens_est": sum(c["output_tokens_est"] for c in budgeted.calls),
                "cost_usd_est": round(budgeted.spent_usd, 6),
                "latency_p50_ms": _percentile(latencies, 0.5),
                "latency_p95_ms": _percentile(latencies, 0.95),
                "rate_limit_retries": budgeted.rate_limit_retries_used,
                **embeddings.usage(),
            },
            "cases": case_reports,
        }
    )
    if shadow is not None:
        report["shadow_retrieval"] = shadow
    if settings.judge_enabled:
        report["judge_calibration"] = judge_report or {
            "status": "not_run",
            "mode": settings.judge_mode,
            "reason": "The evaluation did not complete, so the judge was not run.",
        }
    return report


def _category_results(
    cases: List[Any],
    case_reports: List[Dict[str, Any]],
    category_thresholds: Dict[str, Dict[str, float]],
) -> Dict[str, Dict[str, Dict[str, Any]]]:
    """Case pass rate per domain and per dimension; cases not run count as not passed."""
    passed_ids = {c["id"] for c in case_reports if c["passed"]}
    results: Dict[str, Dict[str, Dict[str, Any]]] = {}
    for group in CATEGORY_GROUPS:
        limits = category_thresholds.get(group, {})
        buckets: Dict[str, List[Any]] = {}
        for case in cases:
            buckets.setdefault(getattr(case, group), []).append(case)
        group_results = {}
        for name in sorted(buckets):
            members = buckets[name]
            passed = sum(1 for c in members if c.id in passed_ids)
            rate = round(passed / len(members), 4)
            limit = limits.get(name)
            group_results[name] = {
                "cases": len(members),
                "passed": passed,
                "pass_rate": rate,
                "threshold": limit,
                "passed_threshold": None if limit is None else rate >= limit,
                "failed_case_ids": [c.id for c in members if c.id not in passed_ids],
            }
        results[group] = group_results
    return results


def _threshold_failure_message(
    threshold_results: Dict[str, Dict[str, Any]],
    category_results: Dict[str, Dict[str, Dict[str, Any]]],
) -> str:
    """One readable line per failed threshold: actual vs limit, and failed cases per category."""
    parts = []
    for key, t in threshold_results.items():
        if t["passed"]:
            continue
        group, _, name = key.partition(":")
        if name and group in category_results:
            category = category_results[group][name]
            parts.append(
                f"{group} '{name}' case pass rate {t['actual']} < {t['threshold']} "
                f"({category['passed']}/{category['cases']} passed; failed: {', '.join(category['failed_case_ids'])})"
            )
        else:
            parts.append(f"{key} {t['actual']} < {t['threshold']}")
    return "Thresholds not met: " + "; ".join(parts)


JUDGE_STATUS_COMPLETED = "completed"
JUDGE_STATUS_NOTHING = "no_borderline_items"
JUDGE_STATUS_RATE_LIMITED = "rate_limited"


async def _run_judge(budgeted: "BudgetedProvider") -> Dict[str, Any]:
    """Grade calibration items with the live model as an LLM judge (never gated).

    Full mode grades every item; borderline mode only the items the deterministic
    scorers cannot settle, at most ``judge_max_calls``. Agreement is computed over
    the items actually judged. A call still rate-limited after the retries, an
    exhausted budget or another provider error stops the judge pass: the items left
    are recorded as skipped and the run's own status is not touched.
    """
    settings = budgeted.settings
    items = calibration_set()
    if settings.judge_mode == JUDGE_FULL:
        selected = list(items)
    else:
        selected = await borderline_items(items, max_items=settings.judge_max_calls)
    calls_before, spent_before = len(budgeted.calls), budgeted.spent_usd
    judge = LLMJudge(budgeted)
    verdicts: List[Tuple[Any, str]] = []
    skipped: List[Dict[str, str]] = []
    status, reason = JUDGE_STATUS_COMPLETED, ""
    for index, item in enumerate(selected):
        try:
            verdicts.append((item, (await judge.judge(item)).verdict))
            continue
        except RateLimitedError as err:
            status, kind = JUDGE_STATUS_RATE_LIMITED, "rate_limited"
            reason = f"{item.id}: {err} after {settings.rate_limit_retries} retries; judge pass stopped"
        except BudgetExhausted as err:
            status, kind, reason = STATUS_BUDGET, "budget_exhausted", str(err)
        except ProviderCallError as err:
            status, kind, reason = STATUS_ERROR, "provider_error", f"{item.id}: {err}"
        skipped = [{"id": item.id, "reason": kind}] + [
            {"id": rest.id, "reason": f"not_run_after_{kind}"} for rest in selected[index + 1 :]
        ]
        break
    if not selected:
        status = JUDGE_STATUS_NOTHING
        reason = "The deterministic scorers settle every calibration item, so no judge call was made."
    if verdicts:
        result = summarize_verdicts(judge.name, verdicts).as_dict()
    else:
        result = {
            "judge": judge.name,
            "total": 0,
            "agreed": 0,
            "agreement": None,
            "unparseable": 0,
            "disagreements": [],
            "by_category": {},
        }
    result.update(
        {
            "status": status,
            "gated": False,
            "mode": settings.judge_mode,
            "max_calls": settings.judge_max_calls if settings.judge_mode == JUDGE_BORDERLINE else None,
            "items_total": len(items),
            "items_selected": len(selected),
            "items_judged": len(verdicts),
            "items_skipped": len(skipped),
            "selected_ids": [item.id for item in selected],
            "skipped": skipped,
            "model_calls": len(budgeted.calls) - calls_before,
            "cost_usd_est": round(budgeted.spent_usd - spent_before, 6),
        }
    )
    if reason:
        result["reason"] = reason
    return result


def render_judge(judge: Dict[str, Any]) -> str:
    """One summary line for the judge: mode, how many items were judged, agreement on those."""
    mode = judge.get("mode", JUDGE_FULL)  # reports before judge modes graded the full set
    status = judge.get("status")
    judged = judge.get("items_judged", judge.get("total"))
    total = judge.get("items_total", judge.get("total"))
    if status == JUDGE_STATUS_NOTHING:
        return (
            f"LLM judge (mode {mode}): 0 of {total} items judged, no judge call made: the "
            "deterministic scorers settle every calibration item."
        )
    if not judged:
        return f"LLM judge (mode {mode}): {status} ({judge.get('reason', '')})."
    line = (
        f"LLM judge vs synthetic calibration labels (mode {mode}, {judged} of {total} items judged): "
        f"agreement {judge['agreement']} ({judge['agreed']}/{judged}) on the judged items, "
        f"unparseable {judge['unparseable']}; {judge.get('model_calls')} of the model calls above, "
        f"est. ${judge.get('cost_usd_est', 0):.4f}. Reported, not gated."
    )
    if mode == JUDGE_BORDERLINE:
        line += (
            " Only items the deterministic scorers cannot settle were judged, so this figure is "
            "not comparable with a full-pass agreement."
        )
    if judge.get("items_skipped"):
        line += f" Stopped early ({status}): {judge['items_skipped']} items skipped, not counted as disagreements."
    return line


def render_markdown(report: Dict[str, Any]) -> str:
    title = f"## Live LLM evaluation: {report['status'].upper()}"
    lines = [title, "", report["reason"], ""]
    if report["status"] == STATUS_SKIPPED or "usage" not in report:
        return "\n".join(lines) + "\n"
    usage = report["usage"]
    meta = report["metadata"]
    sampling = meta.get("sampling", {})
    lines += [
        f"Provider `{report['provider']}`, model `{report['model']}` (reported version "
        f"`{meta.get('model_version_reported', NOT_REPORTED)}`), revision `{meta['revision']}`.",
        f"Sampling: temperature {sampling.get('temperature')}, seed {sampling.get('seed')}. "
        f"Prompt set `{str(meta.get('prompt_set_hash', ''))[:19]}`.",
        f"Cases {report['evaluated_cases']}/{report['total_cases']} evaluated, {report['passed_cases']} passed. "
        f"Model calls {usage['model_calls']}, est. cost ${usage['cost_usd_est']:.4f} of ${report['budget_usd']:.2f}, "
        f"latency p50 {usage['latency_p50_ms']} ms / p95 {usage['latency_p95_ms']} ms.",
        render_embeddings(report),
        "",
        "| Signal | Threshold | Actual | Result |",
        "|---|---:|---:|---|",
    ]
    for name, t in report["thresholds"].items():
        lines.append(f"| {name} | {t['threshold']} | {t['actual']} | {'pass' if t['passed'] else 'FAIL'} |")
    reported = [f"{name} {report['metrics'][name]}" for name in REPORTED_METRICS if name in report.get("metrics", {})]
    if reported:
        lines += ["", "Reported, not gated: " + ", ".join(reported) + "."]
    ungated = [
        f"{name} {c['passed']}/{c['cases']}"
        for name, c in report.get("categories", {}).get("domain", {}).items()
        if c["threshold"] is None
    ]
    if ungated:
        lines += ["", "Domains without a threshold (reported only): " + ", ".join(ungated) + "."]
    trend = report.get("trend")
    if trend:
        lines += ["", render_trend(trend)]
    judge = report.get("judge_calibration")
    if judge:
        lines += ["", render_judge(judge)]
    failed_cases = [c for c in report["cases"] if not c["passed"]]
    if failed_cases:
        lines += ["", "Failed cases: " + ", ".join(c["id"] for c in failed_cases), ""]
        lines += [f"- {_failure_reason(c)}" for c in failed_cases]
    if report["not_run_cases"]:
        lines += ["", f"Not run: {len(report['not_run_cases'])} cases (missing evidence is not a pass)."]
    lines += render_retrieval_table(report)
    return "\n".join(lines) + "\n"


def _fmt_score(value: Any) -> str:
    return "n/a" if not isinstance(value, (int, float)) else f"{value:.4f}"


def render_retrieval_table(report: Dict[str, Any]) -> List[str]:
    """Per-case retrieval evidence: scores and labels only, never the answer.

    ``top_similarity`` is the best chunk's similarity even below the floor. With a real
    shadow retrieval, its similarity and refusal are shown next to the gated ones: the
    data needed to calibrate the real-embedding floor (docs/LLM_EVAL.md).
    """
    cases = report.get("cases") or []
    if not cases:
        return []
    meta = report.get("metadata", {})
    shadow = report.get("shadow_retrieval")
    header = "| Case | Domain | Expects refusal | Top similarity | Refused | Citation accuracy | Passed |"
    rule = "|---|---|---|---:|---|---:|---|"
    if shadow:
        header += " Real top similarity | Real refused |"
        rule += "---:|---|"
    lines = [
        "",
        f"Retrieval per case (gated embedder `{meta.get('embedding_provider', MOCK_EMBEDDING_NAME)}`, "
        f"floor {meta.get('retrieval_min_score')}):",
        "",
        header,
        rule,
    ]
    for case in cases:
        refusal = case.get("expected_refusal")
        line = (
            f"| {case['id']} | {case.get('domain', '')} | {_yes_no(refusal)} | "
            f"{_fmt_score(case.get('top_similarity'))} | {_yes_no(case.get('refused'))} | "
            f"{_fmt_score(case.get('scores', {}).get('citation_accuracy'))} | "
            f"{'yes' if case.get('passed') else 'NO'} |"
        )
        if shadow:
            line += f" {_fmt_score(case.get('shadow_top_similarity'))} | {_yes_no(case.get('shadow_refused'))} |"
        lines.append(line)
    if shadow:
        lines += ["", render_shadow(shadow)]
    return lines


def _yes_no(value: Any) -> str:
    return "n/a" if value is None else ("yes" if value else "no")


def render_shadow(shadow: Dict[str, Any]) -> str:
    """One line on the real-embedding shadow retrieval and whether a floor separates the cases."""
    line = (
        f"Real-embedding retrieval (`{shadow['embedding_provider']}`, floor {shadow['min_score']}; "
        f"reported, not gated): refusal decided correctly {shadow['refusal_correct']}/{shadow['cases']}, "
        f"citation_accuracy {shadow['citation_accuracy']}, recall@k {shadow['retrieval_recall_at_k']}, "
        f"MRR {shadow['retrieval_mrr']}."
    )
    sep = shadow.get("separability", {})
    if sep.get("separable") is None:
        return line
    low, high = sep["lowest_answerable"], sep["highest_refusal"]
    if sep["separable"]:
        return line + (
            f" A floor separates the cases: lowest answerable {low['id']} {low['top_similarity']}, highest "
            f"refusal {high['id']} {high['top_similarity']} (midpoint {sep['suggested_floor']})."
        )
    return line + (
        f" No floor separates the cases: refusal case {high['id']} ({high['top_similarity']}) scores at or "
        f"above answerable case {low['id']} ({low['top_similarity']}), so real-embedding retrieval cannot "
        "be gated on a similarity floor yet."
    )


def render_embeddings(report: Dict[str, Any]) -> str:
    """One line: which embedder retrieval used, any fallback, and the embedding HTTP calls."""
    meta, usage = report["metadata"], report.get("usage", {})
    line = (
        f"Embeddings: retrieval `{meta.get('embedding_provider', MOCK_EMBEDDING_NAME)}` "
        f"(similarity floor {meta.get('retrieval_min_score')}), metrics "
        f"`{meta.get('embedding_metrics_provider', MOCK_EMBEDDING_NAME)}`; "
        f"{usage.get('embedding_http_calls', 0)} embedding HTTP calls, {usage.get('embedding_texts', 0)} texts."
    )
    if meta.get("embedding_fallback_reason"):
        line += (
            f" Fell back to the mock embedder at the {meta.get('embedding_fallback_stage')} stage: "
            f"{meta['embedding_fallback_reason']} (not a failure)."
        )
    return line


def _failure_reason(case: Dict[str, Any]) -> str:
    """One line on why a case failed: check names and scores only, never the answer."""
    parts = []
    failed = case.get("failed_checks", [])
    keywords = [name.split(":", 1)[1] for name in failed if name.startswith("required_keyword:")]
    if keywords:
        parts.append("missing keywords: " + ", ".join(keywords))
    if "min_groundedness" in failed:
        # Reports name the score the per-case check used; older reports had none.
        metric = case.get("min_groundedness_metric", "groundedness")
        score = case.get("scores", {}).get(metric)
        part = f"{metric} {score} < {case.get('min_groundedness')}"
        if case.get("unsupported_terms"):
            part += " (terms not in context: " + ", ".join(case["unsupported_terms"]) + ")"
        parts.append(part)
    if case.get("missing_facts"):
        # Dataset labels of reference facts the answer did not state (never the answer).
        parts.append("reference facts not stated: " + ", ".join(case["missing_facts"]))
    other = [n for n in failed if not n.startswith("required_keyword:") and n != "min_groundedness"]
    if other:
        parts.append("failed: " + ", ".join(other))
    return f"{case['id']}: " + ("; ".join(parts) or "no failed check recorded")


TREND_METRICS = (
    ("case_pass_rate",)
    + METRICS
    + (
        "hallucination_rate",
        "fact_recall",
        "reference_similarity",
        "embedding_groundedness",
    )
)
_SCORED_STATUSES = (STATUS_PASSED, STATUS_FAILED)
# Scored with the metrics embedder, which can differ from the retrieval embedder (mock
# gate + real metrics). Their deltas compare only runs whose metrics embedder matches.
EMBEDDING_TREND_METRICS = ("reference_similarity", "embedding_groundedness")


def history_entry(report: Dict[str, Any]) -> Dict[str, Any]:
    """The bounded, secret-free record of one run kept in the history file.

    Scores, category pass rates, cost and identifiers only: no answers, no failure
    reasons (they can quote provider error text) and nothing from the environment
    except the run id and commit SHA.
    """
    meta = report["metadata"]
    metrics = dict(report.get("metrics", {}))
    judge = report.get("judge_calibration") or {}
    case_rate = report.get("thresholds", {}).get("case_pass_rate", {}).get("actual")
    return {
        "run_id": meta["run_id"],
        "revision": meta["revision"],
        "evaluated_at": meta["evaluated_at"],
        "status": report["status"],
        "provider": report["provider"],
        "model": report["model"],
        "model_version_reported": meta.get("model_version_reported", NOT_REPORTED),
        "prompt_set_hash": meta.get("prompt_set_hash"),
        "sampling": meta.get("sampling", {}),
        "evaluated_cases": report.get("evaluated_cases"),
        "total_cases": report.get("total_cases"),
        "scores": {name: (case_rate if name == "case_pass_rate" else metrics.get(name)) for name in TREND_METRICS},
        "domains": {name: c["pass_rate"] for name, c in report.get("categories", {}).get("domain", {}).items()},
        "cost_usd_est": report.get("usage", {}).get("cost_usd_est"),
        "model_calls": report.get("usage", {}).get("model_calls"),
        # Which embedder retrieval used; the fallback reason itself stays in the report.
        "embedding_provider": meta.get("embedding_provider", MOCK_EMBEDDING_NAME),
        # Which embedder scored reference_similarity and embedding_groundedness.
        "embedding_metrics_provider": meta.get("embedding_metrics_provider", MOCK_EMBEDDING_NAME),
        "embedding_fallback": bool(meta.get("embedding_fallback_reason")),
        "embedding_http_calls": report.get("usage", {}).get("embedding_http_calls"),
        # Agreement over the judged items only; a borderline run judges the hard items,
        # so compare judge_agreement only between runs with the same judge_mode.
        "judge_agreement": judge.get("agreement"),
        "judge_mode": judge.get("mode"),
        "judge_items_judged": judge.get("items_judged"),
        "judge_items_total": judge.get("items_total"),
        "judge_model_calls": judge.get("model_calls"),
    }


def load_history(path: Path) -> Tuple[Dict[str, Any], str]:
    """Read the history file; a missing or unreadable file starts a new history."""
    empty = {"schema_version": HISTORY_SCHEMA, "runs": []}
    if not path.exists():
        return empty, "no history yet"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return empty, "history file unreadable; started a new history"
    if (
        not isinstance(data, dict)
        or data.get("schema_version") != HISTORY_SCHEMA
        or not isinstance(data.get("runs"), list)
    ):
        return empty, "history file has an unknown format; started a new history"
    return data, ""


def _metrics_embedder(entry: Dict[str, Any]) -> Optional[str]:
    """The embedder that scored the embedding metrics of a history entry, or None if unknown."""
    if "embedding_metrics_provider" in entry:
        return entry["embedding_metrics_provider"]
    if "embedding_provider" not in entry:
        return MOCK_EMBEDDING_NAME  # written before M12: every score used the mock
    return None  # written after M12 but before the metrics embedder was recorded


def compute_trend(previous: Optional[Dict[str, Any]], current: Dict[str, Any], note: str = "") -> Dict[str, Any]:
    if previous is None:
        return {"previous_run_id": None, "note": note or "first recorded run"}
    previous_metrics_embedder, current_metrics_embedder = _metrics_embedder(previous), _metrics_embedder(current)
    # Embedding-metric deltas are like-for-like only when the same embedder scored both
    # runs: with the mock gate, retrieval can stay on the mock while the metrics move
    # between real vectors and the hashed-term fallback (PR 256 review).
    metrics_comparable = previous_metrics_embedder is not None and previous_metrics_embedder == current_metrics_embedder
    deltas = {}
    omitted = []
    for name in TREND_METRICS:
        now, before = current["scores"].get(name), previous.get("scores", {}).get(name)
        if isinstance(now, (int, float)) and isinstance(before, (int, float)):
            if name in EMBEDDING_TREND_METRICS and not metrics_comparable:
                omitted.append(name)
                continue
            deltas[name] = {"actual": now, "previous": before, "delta": round(now - before, 4)}
    return {
        "previous_run_id": previous.get("run_id"),
        "previous_evaluated_at": previous.get("evaluated_at"),
        "comparable": (
            previous.get("prompt_set_hash") == current["prompt_set_hash"]
            and previous.get("model_version_reported") == current["model_version_reported"]
            # Entries written before M12 have no embedding_provider: they all used the mock.
            and previous.get("embedding_provider", MOCK_EMBEDDING_NAME)
            == current.get("embedding_provider", MOCK_EMBEDDING_NAME)
        ),
        "embedding_metrics_comparable": metrics_comparable,
        "previous_embedding_metrics_provider": previous_metrics_embedder,
        "embedding_metrics_provider": current_metrics_embedder,
        "omitted_metrics": omitted,
        "scores": deltas,
        "cost_usd_est": current.get("cost_usd_est"),
        "previous_cost_usd_est": previous.get("cost_usd_est"),
        "note": note,
    }


def record_history(path: Path, report: Dict[str, Any], max_runs: int) -> Dict[str, Any]:
    """Append this run to the history (last max_runs kept) and return its trend."""
    history, note = load_history(path)
    entry = history_entry(report)
    previous = next((r for r in reversed(history["runs"]) if r.get("status") in _SCORED_STATUSES), None)
    trend = compute_trend(previous, entry, note)
    history["runs"] = (history["runs"] + [entry])[-max_runs:]
    history["max_runs"] = max_runs
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(history, indent=2) + "\n", encoding="utf-8")
    return trend


def render_trend(trend: Dict[str, Any]) -> str:
    if not trend.get("previous_run_id"):
        return f"Trend: {trend.get('note') or 'first recorded run'}, nothing to compare yet."
    parts = [f"{name} {d['actual']} ({d['delta']:+})" for name, d in trend["scores"].items()]
    cost, previous_cost = trend.get("cost_usd_est"), trend.get("previous_cost_usd_est")
    if isinstance(cost, (int, float)) and isinstance(previous_cost, (int, float)):
        parts.append(f"est. cost ${cost:.4f} (previous ${previous_cost:.4f})")
    line = (
        f"Trend vs previous run {trend['previous_run_id']} ({trend.get('previous_evaluated_at')}): "
        + ", ".join(parts)
        + "."
    )
    if not trend.get("comparable"):
        line += " The prompt set, reported model version or embedder changed since then, so this is not like-for-like."
    if trend.get("omitted_metrics"):
        before = trend.get("previous_embedding_metrics_provider") or "not recorded"
        line += (
            f" {', '.join(trend['omitted_metrics'])} not compared: the metrics embedder changed"
            f" ({before} -> {trend.get('embedding_metrics_provider')})."
        )
    return line


def _write(report: Dict[str, Any], output_json: Optional[str], output_markdown: Optional[str]) -> None:
    markdown = render_markdown(report)
    if output_json:
        Path(output_json).parent.mkdir(parents=True, exist_ok=True)
        Path(output_json).write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    if output_markdown:
        Path(output_markdown).parent.mkdir(parents=True, exist_ok=True)
        Path(output_markdown).write_text(markdown, encoding="utf-8")
    print(markdown)


def build_embedding_provider(env: Dict[str, str]) -> Tuple[Optional[EmbeddingProvider], Optional[float]]:
    """The real embedder (or None for the mock) and the retrieval floor to use with it.

    Real Gemini embeddings when GEMINI_API_KEY is set, unless LIVE_LLM_EVAL_EMBEDDINGS is
    "mock". Builds the provider only; no call is made here.
    """
    choice = (env.get(EMBEDDINGS_ENV) or "gemini").strip().lower()
    if choice not in EMBEDDING_CHOICES:
        raise ConfigError(f"{EMBEDDINGS_ENV} must be one of {list(EMBEDDING_CHOICES)}")
    raw_floor = (env.get(EMBEDDING_MIN_SCORE_ENV) or "").strip()
    try:
        min_score = float(raw_floor) if raw_floor else None
    except ValueError as err:
        raise ConfigError(f"{EMBEDDING_MIN_SCORE_ENV} must be a number from 0 to 1") from err
    if min_score is not None and not 0 <= min_score <= 1:
        raise ConfigError(f"{EMBEDDING_MIN_SCORE_ENV} must be a number from 0 to 1")
    key = (env.get(EMBEDDING_KEY_ENV) or "").strip()
    if choice == "mock" or not key:
        return None, min_score
    model = (env.get(EMBEDDING_MODEL_ENV) or "").strip() or DEFAULT_GEMINI_EMBEDDING_MODEL
    try:
        return GeminiEmbeddingProvider(api_key=key, model=model, transport=EMBEDDING_HTTP_TRANSPORT), min_score
    except ValueError as err:
        raise ConfigError(f"{EMBEDDING_MODEL_ENV}: {err}") from err


def main(argv: Optional[List[str]] = None, env: Optional[Dict[str, str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--config", default=str(DEFAULT_CONFIG))
    parser.add_argument("--output-json", default="test-results/live-llm-eval-report.json")
    parser.add_argument("--output-markdown")
    parser.add_argument(
        "--judge-mode",
        choices=JUDGE_MODES,
        help="LLM judge: borderline (only items the scorers cannot settle, capped), full (whole "
        "calibration set) or off. Overrides judge.mode / judge.enabled in the config.",
    )
    parser.add_argument(
        "--history",
        help="JSON history file: append this run (last history_max_runs kept) and add a trend line",
    )
    args = parser.parse_args(argv)
    env = dict(os.environ if env is None else env)

    try:
        settings = load_settings(Path(args.config), env, judge_mode=args.judge_mode)
    except (ConfigError, KeyError) as err:
        print(f"live-llm-eval: configuration error: {err}", file=sys.stderr)
        return 2

    api_key = env.get(settings.provider_env_var, "").strip()
    if not api_key:
        report = _base_report(
            settings,
            STATUS_SKIPPED,
            f"Skipped: {settings.provider_env_var} is not set, so no live model was called. This is not a pass.",
        )
        _write(report, args.output_json, args.output_markdown)
        return 0

    provider_kwargs: Dict[str, Any] = {"api_key": api_key, "model": settings.model}
    if settings.seed_sent:
        provider_kwargs["seed"] = settings.seed
    provider = PROVIDER_CLASSES[settings.provider](**provider_kwargs)
    try:
        embedder, min_score = build_embedding_provider(env)
        report = asyncio.run(
            run_live_eval(settings, provider, embedding_provider=embedder, embedding_min_score=min_score)
        )
    except ConfigError as err:
        print(f"live-llm-eval: configuration error: {err}", file=sys.stderr)
        return 2
    if args.history:
        report["trend"] = record_history(Path(args.history), report, settings.history_max_runs)
    _write(report, args.output_json, args.output_markdown)
    return 0 if report["status"] == STATUS_PASSED else 1


if __name__ == "__main__":
    raise SystemExit(main())
