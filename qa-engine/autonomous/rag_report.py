"""Measured RAG scores for the local quality gates.

The gates in orchestrator.py, remediation.py and autonomous/tools.py read the
report that ``ai-engine/run_rag_benchmark.py`` writes. A score is never assumed:
when the report is missing, unreadable, incomplete or from another revision, the
scores stay "not measured" (None) and the gate fails with the reason. The same
applies when a revision is not a full commit SHA, for example because git gave none
or the all-zero placeholder, and when no question passed.
"""

import json
import re
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Dict, List, Optional

from quality_gate import QualityGateInput, QualityGatePolicy, QualityGateResult, evaluate_policy_gate

RAG_REPORT_PATH = Path("test-results") / "rag-eval-report.json"
RAG_REPORT_COMMAND = "GITHUB_SHA=$(git rev-parse HEAD) python ai-engine/run_rag_benchmark.py"

_COMMIT_SHA = re.compile(r"(?!0{40})[0-9a-f]{40}")

# Benchmark metric -> QualityGateInput field.
_GATED_METRICS = {
    "groundedness": "rag_groundedness_score",
    "context_relevance": "rag_context_relevance_score",
    "citation_accuracy": "rag_citation_accuracy_score",
    "truthful_refusal": "rag_truthful_refusal_score",
}


@dataclass(frozen=True)
class RagMeasurement:
    """Scores read from one benchmark report, or the reasons there are none."""

    scores: Dict[str, float] = field(default_factory=dict)  # QualityGateInput keyword arguments
    problems: List[str] = field(default_factory=list)
    report: Dict[str, Any] = field(default_factory=dict)

    @property
    def usable(self) -> bool:
        return bool(self.scores) and not self.problems

    def summary(self) -> Dict[str, Any]:
        return {
            "status": "MEASURED" if self.scores else "NOT_MEASURED",
            "report": RAG_REPORT_PATH.as_posix(),
            "scores": dict(self.scores),
            "problems": list(self.problems),
        }


def _not_measured(reason: str) -> RagMeasurement:
    return RagMeasurement(problems=[f"RAG evaluation not measured: {reason}. Run: {RAG_REPORT_COMMAND}"])


def _score(value: Any) -> Optional[float]:
    """The value as a score in 0..1, or None when it is not one."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if 0.0 <= value <= 1.0 else None  # also refuses NaN and infinity


def read_rag_measurement(repo_root: Path, revision: str) -> RagMeasurement:
    """Read the benchmark report of ``revision``; anything doubtful is "not measured"."""
    if not isinstance(revision, str) or not _COMMIT_SHA.fullmatch(revision):
        return _not_measured("the current revision is not a known commit")
    path = repo_root / RAG_REPORT_PATH
    if not path.is_file():
        return _not_measured(f"no report at {RAG_REPORT_PATH.as_posix()}")
    try:
        report = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        return _not_measured("the report cannot be read")
    metrics = report.get("metrics") if isinstance(report, dict) else None
    metadata = report.get("metadata") if isinstance(report, dict) else None
    if not isinstance(metrics, dict) or not isinstance(metadata, dict):
        return _not_measured("the report has no metrics or metadata")
    if metadata.get("revision") != revision:
        return _not_measured("the report belongs to another or an unknown revision")

    total, passed, failed = (report.get(f"{name}_queries") for name in ("total", "passed", "failed"))
    if type(total) is not int or type(failed) is not int or total < 1:
        return _not_measured("the report has no evaluated questions")
    if type(passed) is not int or passed < 1:
        return _not_measured("no question passed")
    measured = {name: _score(metrics.get(name)) for name in _GATED_METRICS}
    missing = sorted(name for name, value in measured.items() if value is None)
    if missing:
        return _not_measured(f"the report has no valid score for {', '.join(missing)}")

    return RagMeasurement(
        scores={_GATED_METRICS[name]: value for name, value in measured.items() if value is not None},
        problems=[f"RAG benchmark: {failed} of {total} questions failed"] if failed else [],
        report=report,
    )


def evaluate_gate_with_rag(
    gate_input: QualityGateInput, policy: QualityGatePolicy, rag: RagMeasurement
) -> QualityGateResult:
    """Evaluate the policy with the measured RAG scores; a missing or bad report fails the gate."""
    result = evaluate_policy_gate(replace(gate_input, **rag.scores), policy=policy)
    if not rag.usable:
        result.violations.extend(rag.problems)
        result.passed = False
        result.status = "FAILED"
    return result
