"""Response models for GET /qa/llm-eval/latest (gap review S25).

The route reports what the committed live-LLM evaluation files say. It never
runs a model and never computes a score of its own: every number comes from
the report or history file written by ``ai-engine/run_live_llm_eval.py``.
"""
from __future__ import annotations

from typing import Dict, List, Literal, Optional

from pydantic import BaseModel, Field


class LlmEvalSources(BaseModel):
    """Repository files the answer was read from (paths relative to the repo root)."""

    config_file: str = Field(description="The evaluation config (thresholds, budget, default model).")
    report_file: Optional[str] = Field(description="The latest run report, when one is committed.")
    history_file: Optional[str] = Field(description="The bounded run history, when one is committed.")


class LlmEvalConfigured(BaseModel):
    """What the committed config asks for. Not a result."""

    provider: Optional[str] = None
    model: Optional[str] = Field(default=None, description="Default model of the default provider.")
    budget_usd: Optional[float] = Field(default=None, description="Hard spend cap per run, in USD.")
    min_case_pass_rate: Optional[float] = None
    domain_thresholds: Dict[str, float] = Field(
        default_factory=dict, description="Minimum case pass rate per dataset domain."
    )


class LlmEvalRun(BaseModel):
    """Identity and outcome of the latest recorded run."""

    run_id: Optional[str] = None
    revision: Optional[str] = Field(default=None, description="Commit SHA the run evaluated.")
    evaluated_at: Optional[str] = Field(default=None, description="ISO 8601 time the run finished.")
    status: str = Field(
        description="Runner status: passed, failed, skipped, budget_exhausted or provider_error."
    )
    passed: Optional[bool] = Field(
        description="True when every threshold was met; null when the run was skipped or the status is unknown."
    )
    provider: Optional[str] = None
    model: Optional[str] = None
    model_version_reported: Optional[str] = Field(
        default=None, description="Model version the provider reported in its responses."
    )
    prompt_set_hash: Optional[str] = Field(
        default=None, description="Hash of the cases, system prompt and retrieval k the model was asked."
    )
    evaluated_cases: Optional[int] = None
    total_cases: Optional[int] = None
    passed_cases: Optional[int] = None


class LlmEvalThreshold(BaseModel):
    """One overall gated signal: actual score against its minimum."""

    name: str
    threshold: Optional[float] = None
    actual: Optional[float] = None
    passed: Optional[bool] = None


class LlmEvalDomain(BaseModel):
    """Case pass rate of one dataset domain. threshold null means reported, not gated."""

    name: str
    cases: Optional[int] = None
    passed_cases: Optional[int] = None
    pass_rate: Optional[float] = None
    threshold: Optional[float] = None
    passed: Optional[bool] = None


class LlmEvalUsage(BaseModel):
    """Model calls and estimated tokens and cost of the latest run."""

    model_calls: Optional[int] = None
    input_tokens_est: Optional[int] = None
    output_tokens_est: Optional[int] = None
    cost_usd_est: Optional[float] = Field(default=None, description="Estimated cost in USD, not an invoice.")
    budget_usd: Optional[float] = None


class LlmEvalTrendPoint(BaseModel):
    """One run from the history file, oldest first."""

    run_id: Optional[str] = None
    evaluated_at: Optional[str] = None
    status: Optional[str] = None
    case_pass_rate: Optional[float] = None
    cost_usd_est: Optional[float] = None
    model: Optional[str] = None
    model_version_reported: Optional[str] = None
    prompt_set_hash: Optional[str] = None


class LlmEvalLatestResponse(BaseModel):
    """Latest committed live-LLM evaluation, or an explicit "no results yet"."""

    state: Literal["results", "no_results"] = Field(
        description="results: a committed report or history was read. no_results: none is committed yet."
    )
    message: str = Field(description="One plain sentence on what this answer is based on.")
    sources: LlmEvalSources
    thresholds_from: Optional[Literal["report", "config"]] = Field(
        default=None,
        description=(
            "Where the thresholds below come from: the run's own report, or (history only) "
            "the committed config, which may have changed since the run."
        ),
    )
    configured: Optional[LlmEvalConfigured] = None
    run: Optional[LlmEvalRun] = None
    thresholds: List[LlmEvalThreshold] = Field(default_factory=list)
    domains: List[LlmEvalDomain] = Field(default_factory=list)
    usage: Optional[LlmEvalUsage] = None
    cost_is_estimate: bool = Field(
        default=True, description="Token counts and cost are character-based estimates."
    )
    trend: List[LlmEvalTrendPoint] = Field(
        default_factory=list, description="Runs from the committed history file, oldest first."
    )
