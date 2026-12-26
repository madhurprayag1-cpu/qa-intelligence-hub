"""Writes a RAG benchmark report where the local gates look for it (synthetic scores)."""

import json
from pathlib import Path

from autonomous.rag_report import RAG_REPORT_PATH

GOOD_METRICS = {"groundedness": 0.97, "context_relevance": 0.91, "citation_accuracy": 0.93, "truthful_refusal": 0.99}


def write_rag_report(root: Path, revision: str, metrics: dict | None = None, **overrides) -> Path:
    report = {
        "total_queries": 15,
        "passed_queries": 15,
        "failed_queries": 0,
        "metrics": GOOD_METRICS if metrics is None else metrics,
        "metadata": {"revision": revision},
        "cases": [],
    }
    path = root / RAG_REPORT_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report | overrides), encoding="utf-8")
    return path
