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
ClaudeProvider caps output at 1024 tokens, so the reservation is a hard
bound; Gemini/OpenAI providers send no output cap, so the run also stops as
soon as recorded spend passes the budget (overshoot at most one response).
Token counts are character-based estimates (the providers do not all report
usage), so treat reported cost as an estimate, not an invoice.

Rate limits: free API tiers (the default is Gemini's free tier) cap requests per
minute. ``min_seconds_between_calls`` paces calls per provider, and a call
rejected with HTTP 429 (rate limited) or 503 (model overloaded) is retried
``rate_limit_retries`` times after ``rate_limit_wait_seconds``. An error that
persists ends the run as ``provider_error``. ``temperature`` sets a
per-provider sampling temperature (Gemini 3 models are meant to run at 1.0;
lower values can make them loop).

Exit codes: 0 passed or skipped, 1 failed / budget exhausted / provider error,
2 configuration error.

Environment overrides: LIVE_LLM_EVAL_PROVIDER, LIVE_LLM_EVAL_MODEL,
LIVE_LLM_EVAL_BUDGET_USD.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import math
import os
import re
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict, List, Optional

import httpx

ROOT = Path(__file__).resolve().parent.parent
for entry in (ROOT, ROOT / "backend", ROOT / "ai-engine", ROOT / "qa-engine"):
    if str(entry) not in sys.path:
        sys.path.insert(0, str(entry))

from app.core.ai_provider import (  # noqa: E402
    AIProvider,
    AIResponse,
    ClaudeProvider,
    GeminiProvider,
    MockEmbeddingProvider,
    OpenAIProvider,
)
from domain_registry import domain_registry  # noqa: E402
from evaluation import aggregate_rag_benchmark  # noqa: E402
from rag import RAGPipeline, VectorIndex  # noqa: E402
from rag_dataset import get_evaluation_dataset  # noqa: E402
from run_rag_benchmark import METRIC_METHODS, query_case, score_case  # noqa: E402

DEFAULT_CONFIG = ROOT / ".qa" / "live-llm-eval.json"
SUPPORTED_SCHEMA = 1
PROVIDER_CLASSES: Dict[str, Callable[..., AIProvider]] = {
    "claude": ClaudeProvider,
    "gemini": GeminiProvider,
    "openai": OpenAIProvider,
}
# Providers that turn failures into answer text instead of raising.
_ERROR_TEXT = re.compile(r"^\[(Gemini|Claude|OpenAI)[^\]]*(Error|Mock)[^\]]*\]")
_RETRYABLE_STATUS = (429, 503)
_RETRYABLE_TEXT = re.compile(r"^\[(Gemini|Claude|OpenAI)[^\]]*Error (429|503)\]")
METRICS = ("groundedness", "context_relevance", "citation_accuracy", "truthful_refusal")
# Reported in the summary but never gated (no thresholds in .qa/live-llm-eval.json).
REPORTED_METRICS = ("fact_recall", "retrieval_recall_at_k", "retrieval_mrr", "term_groundedness", "hallucination_rate")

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


def load_settings(config_path: Path, env: Dict[str, str]) -> RunSettings:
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
    )


@dataclass
class BudgetedProvider(AIProvider):
    """Wraps a live provider: enforces the budget and records every call."""

    inner: AIProvider
    settings: RunSettings
    spent_usd: float = 0.0
    calls: List[Dict[str, Any]] = field(default_factory=list)
    is_mock: bool = False
    rate_limit_retries_used: int = 0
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
                raise ProviderCallError(
                    f"HTTP {err.response.status_code} from {self.provider}{suffix}"
                ) from None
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
            rest = _safe_detail((response.text or "")[marker.end():].lstrip(": "))
            suffix = f" {rest}" if rest else ""
            raise ProviderCallError(
                f"Provider returned an error response: {marker.group(0)}{suffix}"
            )
        output_tokens = self.estimate_tokens(response.text or "")
        call_cost = self.cost(input_tokens, output_tokens)
        self.spent_usd += call_cost
        self.calls.append({
            "latency_ms": latency_ms,
            "input_tokens_est": input_tokens,
            "output_tokens_est": output_tokens,
            "cost_usd_est": round(call_cost, 6),
        })
        if self.spent_usd > self.settings.budget_usd:
            # Only possible when a provider does not cap output at
            # max_output_tokens; stop so the overshoot is at most one response.
            raise BudgetExhausted(
                f"Last response took spend to ${self.spent_usd:.6f}, over the "
                f"${self.settings.budget_usd:.2f} budget"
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
            # Retrieval uses the hermetic hashed-term embedder in the live run too: the
            # backend has no real embedding provider yet, so retrieval metrics here
            # measure that embedder, not a production one.
            "embedding_provider": "mock_hashed_terms",
            "metric_methods": METRIC_METHODS,
        },
    }


async def run_live_eval(
    settings: RunSettings,
    provider: AIProvider,
    dataset: Optional[list] = None,
) -> Dict[str, Any]:
    budgeted = BudgetedProvider(inner=provider, settings=settings)
    pipeline = RAGPipeline(ai_provider=budgeted, embedding_provider=MockEmbeddingProvider(), index=VectorIndex())
    pipeline.bootstrap_registered_domains(domain_registry)
    cases = list(dataset if dataset is not None else get_evaluation_dataset())[: settings.max_cases]
    if not cases:
        raise ConfigError("Evaluation dataset is empty")

    evaluations, case_reports = [], []
    status, reason = STATUS_PASSED, ""
    for case in cases:
        try:
            result = await query_case(pipeline, case)
        except BudgetExhausted as err:
            status, reason = STATUS_BUDGET, str(err)
            break
        except ProviderCallError as err:
            status, reason = STATUS_ERROR, f"{case.id}: {err}"
            break
        case_evals, case_report = score_case(case, result)
        evaluations.append(case_evals)
        case_reports.append(case_report)

    not_run = [c.id for c in cases[len(case_reports):]]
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

    if status == STATUS_PASSED and not all(t["passed"] for t in threshold_results.values()):
        failed = [k for k, t in threshold_results.items() if not t["passed"]]
        status, reason = STATUS_FAILED, f"Thresholds not met: {', '.join(failed)}"

    latencies = [c["latency_ms"] for c in budgeted.calls]
    report = _base_report(settings, status, reason or "All thresholds met")
    report.update({
        "total_cases": len(cases),
        "evaluated_cases": len(case_reports),
        "passed_cases": passed_cases,
        "not_run_cases": not_run,
        "metrics": metrics,
        "thresholds": threshold_results,
        "usage": {
            "model_calls": len(budgeted.calls),
            "input_tokens_est": sum(c["input_tokens_est"] for c in budgeted.calls),
            "output_tokens_est": sum(c["output_tokens_est"] for c in budgeted.calls),
            "cost_usd_est": round(budgeted.spent_usd, 6),
            "latency_p50_ms": _percentile(latencies, 0.5),
            "latency_p95_ms": _percentile(latencies, 0.95),
            "rate_limit_retries": budgeted.rate_limit_retries_used,
        },
        "cases": case_reports,
    })
    return report


def render_markdown(report: Dict[str, Any]) -> str:
    title = f"## Live LLM evaluation: {report['status'].upper()}"
    lines = [title, "", report["reason"], ""]
    if report["status"] == STATUS_SKIPPED or "usage" not in report:
        return "\n".join(lines) + "\n"
    usage = report["usage"]
    lines += [
        f"Provider `{report['provider']}`, model `{report['model']}`, revision `{report['metadata']['revision']}`.",
        f"Cases {report['evaluated_cases']}/{report['total_cases']} evaluated, {report['passed_cases']} passed. "
        f"Model calls {usage['model_calls']}, est. cost ${usage['cost_usd_est']:.4f} of ${report['budget_usd']:.2f}, "
        f"latency p50 {usage['latency_p50_ms']} ms / p95 {usage['latency_p95_ms']} ms.",
        "",
        "| Signal | Threshold | Actual | Result |",
        "|---|---:|---:|---|",
    ]
    for name, t in report["thresholds"].items():
        lines.append(f"| {name} | {t['threshold']} | {t['actual']} | {'pass' if t['passed'] else 'FAIL'} |")
    reported = [f"{name} {report['metrics'][name]}" for name in REPORTED_METRICS if name in report.get("metrics", {})]
    if reported:
        lines += ["", "Reported, not gated: " + ", ".join(reported) + "."]
    failed_cases = [c for c in report["cases"] if not c["passed"]]
    if failed_cases:
        lines += ["", "Failed cases: " + ", ".join(c["id"] for c in failed_cases), ""]
        lines += [f"- {_failure_reason(c)}" for c in failed_cases]
    if report["not_run_cases"]:
        lines += ["", f"Not run: {len(report['not_run_cases'])} cases (missing evidence is not a pass)."]
    return "\n".join(lines) + "\n"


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
    other = [n for n in failed if not n.startswith("required_keyword:") and n != "min_groundedness"]
    if other:
        parts.append("failed: " + ", ".join(other))
    return f"{case['id']}: " + ("; ".join(parts) or "no failed check recorded")


def _write(report: Dict[str, Any], output_json: Optional[str], output_markdown: Optional[str]) -> None:
    markdown = render_markdown(report)
    if output_json:
        Path(output_json).parent.mkdir(parents=True, exist_ok=True)
        Path(output_json).write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    if output_markdown:
        Path(output_markdown).parent.mkdir(parents=True, exist_ok=True)
        Path(output_markdown).write_text(markdown, encoding="utf-8")
    print(markdown)


def main(argv: Optional[List[str]] = None, env: Optional[Dict[str, str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--config", default=str(DEFAULT_CONFIG))
    parser.add_argument("--output-json", default="test-results/live-llm-eval-report.json")
    parser.add_argument("--output-markdown")
    args = parser.parse_args(argv)
    env = dict(os.environ if env is None else env)

    try:
        settings = load_settings(Path(args.config), env)
    except (ConfigError, KeyError) as err:
        print(f"live-llm-eval: configuration error: {err}", file=sys.stderr)
        return 2

    api_key = env.get(settings.provider_env_var, "").strip()
    if not api_key:
        report = _base_report(
            settings, STATUS_SKIPPED,
            f"Skipped: {settings.provider_env_var} is not set, so no live model was called. "
            "This is not a pass.",
        )
        _write(report, args.output_json, args.output_markdown)
        return 0

    provider = PROVIDER_CLASSES[settings.provider](api_key=api_key, model=settings.model)
    try:
        report = asyncio.run(run_live_eval(settings, provider))
    except ConfigError as err:
        print(f"live-llm-eval: configuration error: {err}", file=sys.stderr)
        return 2
    _write(report, args.output_json, args.output_markdown)
    return 0 if report["status"] == STATUS_PASSED else 1


if __name__ == "__main__":
    raise SystemExit(main())
