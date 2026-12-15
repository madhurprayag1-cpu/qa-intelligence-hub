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

``borderline_items`` picks the calibration items the deterministic scorers cannot
settle, so the nightly can spend its few LLM-judge calls only where a model adds
information (see JUDGE_MODES and docs/LLM_EVAL.md).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Protocol, Sequence, Tuple

from app.core.ai_provider import AIProvider, AIResponse
from calibration_set import DATA_PROVENANCE, GROUNDED, UNGROUNDED, CalibrationItem
from evaluation import Evaluation, groundedness, term_groundedness

UNPARSEABLE = "unparseable"

# How much of the calibration set the live LLM judge grades.
JUDGE_BORDERLINE = "borderline"  # only items the deterministic scorers cannot settle, capped
JUDGE_FULL = "full"  # every calibration item
JUDGE_OFF = "off"  # no judge calls
JUDGE_MODES = (JUDGE_BORDERLINE, JUDGE_FULL, JUDGE_OFF)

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


def summarize_verdicts(
    judge_name: str, verdicts: Sequence[Tuple[CalibrationItem, str]]
) -> CalibrationResult:
    """Agreement with the labels over the (item, verdict) pairs that were judged."""
    if not verdicts:
        raise ValueError("no judged items to summarize")
    agreed, unparseable = 0, 0
    disagreements: List[Dict[str, str]] = []
    by_category: Dict[str, Dict[str, Any]] = {}
    for item, verdict in verdicts:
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
        judge=judge_name,
        total=len(verdicts),
        agreed=agreed,
        agreement=round(agreed / len(verdicts), 4),
        unparseable=unparseable,
        disagreements=disagreements,
        by_category=dict(sorted(by_category.items())),
    )


async def calibrate(judge: Judge, items: Sequence[CalibrationItem]) -> CalibrationResult:
    """Run the judge over the labelled items and count agreement with the labels."""
    if not items:
        raise ValueError("calibration set is empty")
    verdicts = [(item, (await judge.judge(item)).verdict) for item in items]
    return summarize_verdicts(judge.name, verdicts)


async def borderline_items(
    items: Sequence[CalibrationItem],
    max_items: Optional[int] = None,
    judges: Optional[Sequence[Judge]] = None,
) -> List[CalibrationItem]:
    """Calibration items the deterministic scorers cannot settle, in a stable order.

    An item is borderline when any deterministic judge disagrees with its label or
    the judges disagree with each other. Items the first judge (the gated
    groundedness scorer) gets wrong come first; within each priority the order goes
    round-robin over categories (items in set order), so a small cap still spreads
    across failure modes. No randomness: the same set always gives the same list.
    """
    judges = list(judges) if judges is not None else scorer_judges()
    priority: Dict[int, Dict[str, List[CalibrationItem]]] = {}
    for item in items:
        verdicts = [(await judge.judge(item)).verdict for judge in judges]
        if verdicts and verdicts[0] != item.label:
            rank = 0
        elif any(v != item.label for v in verdicts):  # also covers judges disagreeing
            rank = 1
        else:
            continue
        priority.setdefault(rank, {}).setdefault(item.category, []).append(item)
    selected: List[CalibrationItem] = []
    for rank in sorted(priority):
        queues = [list(queue) for queue in priority[rank].values()]  # categories in first-seen order
        while any(queues):
            for queue in queues:
                if queue:
                    selected.append(queue.pop(0))
    return selected if max_items is None else selected[:max_items]
