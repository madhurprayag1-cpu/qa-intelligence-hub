"""Read-only view of the committed live-LLM evaluation results (gap review S25).

``GET /qa/llm-eval/latest`` reads files from the repository's ``.qa`` folder
(shipped with the Vercel function through ``includeFiles``) and reports them:

* ``.qa/live-llm-eval.json``: the evaluation config (always committed);
* ``.qa/live-llm-eval-report.json``: a run report, the JSON that
  ``ai-engine/run_live_llm_eval.py --output-json`` writes;
* ``.qa/live-llm-eval-history.json``: the bounded run history that
  ``--history`` writes.

The nightly workflow keeps the report and history in its evidence artifact and
does not commit them, so until someone commits them the route answers 200 with
``state: "no_results"`` and the configured thresholds. It never calls a model,
writes nothing and returns no answers, case details or failure reasons (those
can quote provider error text).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends

from app.core.rate_limit import enforce_qa_post_rate_limit
from app.schemas.llm_eval import (
    LlmEvalConfigured,
    LlmEvalDomain,
    LlmEvalLatestResponse,
    LlmEvalRun,
    LlmEvalSources,
    LlmEvalThreshold,
    LlmEvalTrendPoint,
    LlmEvalUsage,
)

# POSTs here share the POST /qa/* budget of app/core/rate_limit.py (GETs are not counted).
router = APIRouter(prefix="/qa/llm-eval", tags=["qa"], dependencies=[Depends(enforce_qa_post_rate_limit)])

REPO_ROOT = Path(__file__).resolve().parents[3]
CONFIG_FILE = ".qa/live-llm-eval.json"
REPORT_FILE = ".qa/live-llm-eval-report.json"
HISTORY_FILE = ".qa/live-llm-eval-history.json"

# Runner statuses (ai-engine/run_live_llm_eval.py) and what they mean for pass/fail.
_PASSED_BY_STATUS = {
    "passed": True,
    "failed": False,
    "budget_exhausted": False,
    "provider_error": False,
    "skipped": None,
}
# Overall config thresholds; min_case_pass_rate gates the score named case_pass_rate.
_CONFIG_THRESHOLD_SCORE = {"min_case_pass_rate": "case_pass_rate"}


def _read_json(relative: str) -> Optional[Dict[str, Any]]:
    """The file's JSON object, or None when it is missing, unreadable or not an object."""
    try:
        data = json.loads((REPO_ROOT / relative).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _num(value: Any) -> Optional[float]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _int(value: Any) -> Optional[int]:
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value


def _str(value: Any) -> Optional[str]:
    return value if isinstance(value, str) else None


def _dict(value: Any) -> Dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _bool(value: Any) -> Optional[bool]:
    return value if isinstance(value, bool) else None


def _meets(actual: Optional[float], threshold: Optional[float]) -> Optional[bool]:
    if actual is None or threshold is None:
        return None
    return actual >= threshold


def _configured(config: Dict[str, Any]) -> LlmEvalConfigured:
    provider = _str(config.get("default_provider"))
    domain_limits = _dict(_dict(config.get("category_thresholds")).get("domain"))
    return LlmEvalConfigured(
        provider=provider,
        model=_str(_dict(config.get("default_models")).get(provider)) if provider else None,
        budget_usd=_num(config.get("budget_usd")),
        min_case_pass_rate=_num(_dict(config.get("thresholds")).get("min_case_pass_rate")),
        domain_thresholds={name: limit for name, raw in domain_limits.items() if (limit := _num(raw)) is not None},
    )


def _run(source: Dict[str, Any], meta: Dict[str, Any]) -> LlmEvalRun:
    status = _str(source.get("status")) or "unknown"
    return LlmEvalRun(
        run_id=_str(meta.get("run_id")),
        revision=_str(meta.get("revision")),
        evaluated_at=_str(meta.get("evaluated_at")),
        status=status,
        passed=_PASSED_BY_STATUS.get(status),
        provider=_str(source.get("provider")),
        model=_str(source.get("model")),
        model_version_reported=_str(meta.get("model_version_reported")),
        prompt_set_hash=_str(meta.get("prompt_set_hash")),
        evaluated_cases=_int(source.get("evaluated_cases")),
        total_cases=_int(source.get("total_cases")),
        passed_cases=_int(source.get("passed_cases")),
    )


def _from_report(report: Dict[str, Any]) -> Dict[str, Any]:
    """Latest run, thresholds, domains and usage exactly as the run report states them."""
    thresholds = [
        LlmEvalThreshold(
            name=name,
            threshold=_num(t.get("threshold")),
            actual=_num(t.get("actual")),
            passed=_bool(t.get("passed")),
        )
        for name, t in _dict(report.get("thresholds")).items()
        if ":" not in name and isinstance(t, dict)
    ]
    domains = [
        LlmEvalDomain(
            name=name,
            cases=_int(c.get("cases")),
            passed_cases=_int(c.get("passed")),
            pass_rate=_num(c.get("pass_rate")),
            threshold=_num(c.get("threshold")),
            passed=_bool(c.get("passed_threshold")),
        )
        for name, c in _dict(_dict(report.get("categories")).get("domain")).items()
        if isinstance(c, dict)
    ]
    usage_raw = report.get("usage")
    usage = None
    if isinstance(usage_raw, dict):
        usage = LlmEvalUsage(
            model_calls=_int(usage_raw.get("model_calls")),
            input_tokens_est=_int(usage_raw.get("input_tokens_est")),
            output_tokens_est=_int(usage_raw.get("output_tokens_est")),
            cost_usd_est=_num(usage_raw.get("cost_usd_est")),
            budget_usd=_num(report.get("budget_usd")),
        )
    return {
        "run": _run(report, _dict(report.get("metadata"))),
        "thresholds": thresholds,
        "domains": domains,
        "usage": usage,
        "thresholds_from": "report",
    }


def _from_history_entry(entry: Dict[str, Any], config: Dict[str, Any]) -> Dict[str, Any]:
    """Latest run from the history alone; its thresholds come from the current config."""
    scores = _dict(entry.get("scores"))
    thresholds = []
    for name, raw in _dict(config.get("thresholds")).items():
        limit = _num(raw)
        score_name = _CONFIG_THRESHOLD_SCORE.get(name, name)
        if limit is None or score_name not in scores:
            continue
        actual = _num(scores.get(score_name))
        thresholds.append(
            LlmEvalThreshold(name=score_name, threshold=limit, actual=actual, passed=_meets(actual, limit))
        )
    domain_limits = _dict(_dict(config.get("category_thresholds")).get("domain"))
    domains = []
    for name, raw in _dict(entry.get("domains")).items():
        rate, limit = _num(raw), _num(domain_limits.get(name))
        domains.append(LlmEvalDomain(name=name, pass_rate=rate, threshold=limit, passed=_meets(rate, limit)))
    usage = LlmEvalUsage(
        model_calls=_int(entry.get("model_calls")),
        cost_usd_est=_num(entry.get("cost_usd_est")),
        budget_usd=_num(config.get("budget_usd")),
    )
    return {
        "run": _run(entry, entry),
        "thresholds": thresholds,
        "domains": domains,
        "usage": usage,
        "thresholds_from": "config",
    }


def _trend(history: Optional[Dict[str, Any]]) -> List[LlmEvalTrendPoint]:
    runs = history.get("runs") if history else None
    if not isinstance(runs, list):
        return []
    return [
        LlmEvalTrendPoint(
            run_id=_str(run.get("run_id")),
            evaluated_at=_str(run.get("evaluated_at")),
            status=_str(run.get("status")),
            case_pass_rate=_num(_dict(run.get("scores")).get("case_pass_rate")),
            cost_usd_est=_num(run.get("cost_usd_est")),
            model=_str(run.get("model")),
            model_version_reported=_str(run.get("model_version_reported")),
            prompt_set_hash=_str(run.get("prompt_set_hash")),
        )
        for run in runs
        if isinstance(run, dict)
    ]


@router.get("/latest", response_model=LlmEvalLatestResponse)
def get_latest_llm_eval() -> LlmEvalLatestResponse:
    """Latest committed live-LLM evaluation: scores vs thresholds, model, cost and trend.

    Read-only. Answers 200 with ``state: "no_results"`` when no run report or
    history is committed (the nightly workflow keeps them in its artifact).
    """
    config = _read_json(CONFIG_FILE) or {}
    report = _read_json(REPORT_FILE)
    history = _read_json(HISTORY_FILE)
    trend = _trend(history)
    sources = LlmEvalSources(
        config_file=CONFIG_FILE,
        report_file=REPORT_FILE if report is not None else None,
        history_file=HISTORY_FILE if history is not None else None,
    )
    configured = _configured(config) if config else None

    if report is not None:
        latest = _from_report(report)
        message = f"Latest run from {REPORT_FILE}."
    else:
        runs = (history or {}).get("runs")
        last_runs = [r for r in runs if isinstance(r, dict)] if isinstance(runs, list) else []
        if not last_runs:
            return LlmEvalLatestResponse(
                state="no_results",
                message=(
                    "No live LLM evaluation results are committed yet. The nightly workflow keeps its report "
                    "and history in the live-llm-eval-evidence artifact; the thresholds shown are the configured ones."
                ),
                sources=sources,
                configured=configured,
            )
        latest = _from_history_entry(last_runs[-1], config)
        message = f"Latest run from {HISTORY_FILE}; thresholds from the current {CONFIG_FILE}."

    return LlmEvalLatestResponse(
        state="results",
        message=message,
        sources=sources,
        configured=configured,
        trend=trend,
        **latest,
    )
