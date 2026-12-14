"""Groundedness judges and their calibration against the labelled set.

Three judges answer the same question, "is this answer supported by this context?":

- ``ScorerJudge``: the deterministic scorers in evaluation.py (no model).
- ``LLMJudge``: an LLM-as-judge behind the provider abstraction. It runs live only
  in the opt-in nightly (run_live_llm_eval.py, and only when the provider key is
  set); tests use it with ``FakeJudgeProvider``.
- ``FakeJudgeProvider``: a deterministic offline AIProvider that answers the judge
  prompt with the claim-level scorer, so the LLM judge's prompt building, parsing
  and calibration code is tested without a network call.

``calibrate`` measures how often a judge agrees with the labels in
calibration_set.py (synthetic, hand-labelled). Agreement on that set is a sanity
check, not a measurement of agreement with human raters.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Protocol, Sequence

from app.core.ai_provider import AIProvider, AIResponse
from calibration_set import DATA_PROVENANCE, GROUNDED, UNGROUNDED, CalibrationItem
from evaluation import Evaluation, groundedness, term_groundedness

UNPARSEABLE = "unparseable"

JUDGE_SYSTEM_PROMPT = (
    "You grade answers from a retrieval-augmented assistant. Decide whether every factual "
    "statement in the ANSWER is supported by the CONTEXT. Numbers, names, negations and "
    "conditions must match the context. A sentence that only says the context does not "
    "cover something is not a factual statement. Reply with exactly one word: GROUNDED or "
    "UNGROUNDED."
)
_CONTEXT_MARK = "CONTEXT:\n"
_ANSWER_MARK = "\n\nANSWER:\n"
_END_MARK = "\n\nVERDICT:"
_VERDICT_RE = re.compile(r"\b(UNGROUNDED|GROUNDED)\b", re.IGNORECASE)


@dataclass
class JudgeVerdict:
    verdict: str  # GROUNDED, UNGROUNDED or UNPARSEABLE
    detail: str = ""


class Judge(Protocol):
    name: str

    async def judge(self, item: CalibrationItem) -> JudgeVerdict:
        ...


@dataclass
class ScorerJudge:
    """Wraps a deterministic scorer: verdict is grounded when the scorer passes."""

    name: str
    scorer: Callable[[str, str], Evaluation]

    async def judge(self, item: CalibrationItem) -> JudgeVerdict:
        result = self.scorer(item.answer, item.context)
        return JudgeVerdict(GROUNDED if result.passed else UNGROUNDED, f"score {result.score}")


def scorer_judges() -> List[ScorerJudge]:
    """The deterministic scorers calibrated by tests/ai/test_llm_calibration.py."""
    return [
        ScorerJudge("groundedness", groundedness),
        ScorerJudge("term_groundedness", term_groundedness),
    ]


def build_judge_prompt(item: CalibrationItem) -> str:
    return f"QUESTION:\n{item.question}\n\n{_CONTEXT_MARK}{item.context}{_ANSWER_MARK}{item.answer}{_END_MARK}"


def parse_verdict(text: str) -> str:
    """First GROUNDED/UNGROUNDED word in the reply, else UNPARSEABLE."""
    match = _VERDICT_RE.search(text or "")
    if not match:
        return UNPARSEABLE
    return GROUNDED if match.group(1).upper() == "GROUNDED" else UNGROUNDED


@dataclass
class LLMJudge:
    """LLM-as-judge through any AIProvider (temperature 0 unless the provider overrides it)."""

    provider: AIProvider
    name: str = "llm_judge"

    async def judge(self, item: CalibrationItem) -> JudgeVerdict:
        response = await self.provider.generate(
            build_judge_prompt(item), system=JUDGE_SYSTEM_PROMPT, temperature=0.0
        )
        verdict = parse_verdict(response.text)
        # Never keep the model's text: only the parsed verdict leaves this function.
        return JudgeVerdict(verdict, "parsed" if verdict != UNPARSEABLE else "no verdict word in reply")


class FakeJudgeProvider(AIProvider):
    """Offline, deterministic stand-in for a judge model (tests and parity checks only)."""

    model_name = "fake-judge-model"

    def __init__(self) -> None:
        self.calls = 0

    async def generate(self, prompt: str, system: Optional[str] = None, temperature: float = 0.0) -> AIResponse:
        self.calls += 1
        try:
            context = prompt.split(_CONTEXT_MARK, 1)[1].split(_ANSWER_MARK, 1)[0]
            answer = prompt.split(_ANSWER_MARK, 1)[1].split(_END_MARK, 1)[0]
        except IndexError:
            return AIResponse(text="I cannot grade this.", model=self.model_name, provider="fake")
        text = "GROUNDED" if groundedness(answer, context).passed else "UNGROUNDED"
        return AIResponse(text=text, model=self.model_name, provider="fake")


@dataclass
class CalibrationResult:
    judge: str
    total: int
    agreed: int
    agreement: float
    unparseable: int
    disagreements: List[Dict[str, str]] = field(default_factory=list)
    by_category: Dict[str, Dict[str, Any]] = field(default_factory=dict)

    def as_dict(self) -> Dict[str, Any]:
        return {
            "judge": self.judge,
            "data_provenance": DATA_PROVENANCE,
            "total": self.total,
            "agreed": self.agreed,
            "agreement": self.agreement,
            "unparseable": self.unparseable,
            "disagreements": self.disagreements,
            "by_category": self.by_category,
        }


async def calibrate(judge: Judge, items: Sequence[CalibrationItem]) -> CalibrationResult:
    """Run the judge over the labelled items and count agreement with the labels."""
    if not items:
        raise ValueError("calibration set is empty")
    agreed, unparseable = 0, 0
    disagreements: List[Dict[str, str]] = []
    by_category: Dict[str, Dict[str, Any]] = {}
    for item in items:
        verdict = (await judge.judge(item)).verdict
        ok = verdict == item.label
        agreed += ok
        unparseable += verdict == UNPARSEABLE
        bucket = by_category.setdefault(item.category, {"total": 0, "agreed": 0})
        bucket["total"] += 1
        bucket["agreed"] += ok
        if not ok:
            disagreements.append({"id": item.id, "label": item.label, "verdict": verdict})
    for bucket in by_category.values():
        bucket["agreement"] = round(bucket["agreed"] / bucket["total"], 4)
    return CalibrationResult(
        judge=judge.name,
        total=len(items),
        agreed=agreed,
        agreement=round(agreed / len(items), 4),
        unparseable=unparseable,
        disagreements=disagreements,
        by_category=dict(sorted(by_category.items())),
    )
