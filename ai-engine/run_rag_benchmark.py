"""Run the deterministic multi-domain RAG benchmark and emit release-gate evidence.

This uses the same hermetic mock providers and registered domain knowledge as the
RAG integration tests. It never calls a live external model or production service.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
for entry in (ROOT, ROOT / "backend", ROOT / "ai-engine", ROOT / "qa-engine"):
    if str(entry) not in sys.path:
        sys.path.insert(0, str(entry))

from app.core.ai_provider import MockAIProvider, MockEmbeddingProvider
from domain_registry import domain_registry
from evaluation import (
    aggregate_rag_benchmark,
    context_relevance,
    evaluate_rag_result,
    missing_facts,
    unsupported_terms,
)
from quality_gate import PRESET_POLICIES
from rag import RAGPipeline, VectorIndex
from rag_dataset import get_evaluation_dataset, keyword_label, keyword_present

STRICT_POLICY = PRESET_POLICIES["PRODUCTION_STRICT"]
STRICT_THRESHOLDS = {
    "groundedness": STRICT_POLICY.min_rag_groundedness,
    "context_relevance": STRICT_POLICY.min_rag_context_relevance,
    "citation_accuracy": STRICT_POLICY.min_rag_citation_accuracy,
    "truthful_refusal": STRICT_POLICY.min_rag_truthful_refusal,
}

# Score that each answerable case's min_groundedness check compares against.
PER_CASE_GROUNDEDNESS_METRIC = "term_groundedness"
# Chunks retrieved per question; also the k of the reported retrieval recall@k.
RETRIEVAL_K = 3
# How the reported metrics are computed (written into each report's metadata).
METRIC_METHODS = {
    "groundedness": "claim_level_sentence_support",
    "term_groundedness": "distinct_claim_term_overlap",
    "fact_recall": "reference_facts_in_answer",
    "hallucination_rate": "unsupported_claims_over_total_claims_pooled",
    "retrieval": f"document_recall_at_{RETRIEVAL_K}_and_mrr_vs_expected_doc",
}


# Retrieval similarity floor for the hashed-term mock embedder.
RETRIEVAL_MIN_SCORE = 0.25


def case_domain(case) -> str | None:
    """The domain a case's retrieval is scoped to (None searches every domain)."""
    return case.domain if case.domain not in ("cross_domain", "unsupported") else None


async def query_case(pipeline: RAGPipeline, case, min_score: float = RETRIEVAL_MIN_SCORE):
    """Run one benchmark case through the pipeline with the benchmark's retrieval settings.

    ``min_score`` is the retrieval similarity floor; it depends on the embedder (the live
    run passes a higher one for real embeddings).
    """
    return await pipeline.query(question=case.query, k=RETRIEVAL_K, min_score=min_score, domain=case_domain(case))


def is_pipeline_refusal(result) -> bool:
    """A refusal counts only when the pipeline refused and returned no evidence, context or citations."""
    no_evidence = not result.retrieved_chunks and not result.context_text.strip() and not result.citations
    return bool(result.refusal and no_evidence)


def score_case(case, result) -> tuple[dict, dict]:
    """Score one RAG query result against its benchmark case.

    Shared by the hermetic benchmark and the opt-in live-LLM evaluation
    (run_live_llm_eval.py) so both apply the same per-case checks.
    Returns (evaluations by metric, case report).
    """
    answer_lower = result.answer.lower()
    # A refusal is valid only when the pipeline explicitly refuses and provides
    # no retrieved evidence, context, or citations.
    is_refusal = is_pipeline_refusal(result)

    # (name, passed) pairs; names say which check failed without storing the answer.
    named_checks: list[tuple[str, bool]] = []
    if case.expected_refusal:
        named_checks.append(("refusal", is_refusal))
        named_checks.extend(
            (f"forbidden_keyword:{word}", word.lower() not in answer_lower) for word in case.forbidden_keywords
        )
    else:
        named_checks.append(("not_refused", not result.refusal))
        named_checks.append(("retrieved_chunks", bool(result.retrieved_chunks)))
        named_checks.extend(
            (f"required_keyword:{keyword_label(keyword)}", keyword_present(keyword, result.answer))
            for keyword in case.required_keywords
        )
        if case.expected_doc_citation:
            named_checks.append(
                (
                    "expected_citation",
                    any(case.expected_doc_citation in citation for citation in result.citations),
                )
            )

    expected_documents = {case.expected_doc_citation} if case.expected_doc_citation else None
    evaluations = evaluate_rag_result(
        question=case.query,
        answer=result.answer,
        context_text=result.context_text,
        retrieved_chunks=result.retrieved_chunks,
        citations=result.citations,
        is_refusal=is_refusal,
        should_refuse=case.expected_refusal,
        expected_document_ids=expected_documents,
        expected_facts=case.expected_facts if not case.expected_refusal else None,
        relevant_document_ids=case.relevant_document_ids if not case.expected_refusal else None,
        retrieval_k=RETRIEVAL_K,
    )
    # Use the dataset's explicit gold relevance keywords for supported queries.
    # Raw-query lexical overlap penalizes valid paraphrases and is not a semantic
    # relevance metric. Refusal cases retain the evaluator's truthful-refusal path.
    if not case.expected_refusal:
        relevance_query = " ".join(keyword_label(k) for k in case.required_keywords) or case.query
        evaluations["context_relevance"] = context_relevance(relevance_query, result.context_text)
    scores = {name: evaluation.score for name, evaluation in evaluations.items()}

    # Keep per-case behavior aligned with the existing RAG audit tests.
    # The strict policy thresholds apply to the aggregate benchmark scores below.
    # The per-case check still uses the term-level score that case.min_groundedness was
    # calibrated on, so live runs keep their pass rate; the claim-level "groundedness"
    # score is reported alongside in "scores" but not gated per case yet.
    if not case.expected_refusal:
        named_checks.append(("min_groundedness", scores[PER_CASE_GROUNDEDNESS_METRIC] >= case.min_groundedness))
    checks = [ok for _, ok in named_checks]
    passed = all(checks)
    report = {
        "id": case.id,
        "dimension": case.dimension,
        "domain": case.domain,
        "passed": passed,
        "scores": scores,
        "checks_passed": sum(checks),
        "checks_total": len(checks),
        "failed_checks": [name for name, ok in named_checks if not ok],
    }
    if not case.expected_refusal:
        report["min_groundedness"] = case.min_groundedness
        report["min_groundedness_metric"] = PER_CASE_GROUNDEDNESS_METRIC
        if "min_groundedness" in report["failed_checks"]:
            report["unsupported_terms"] = unsupported_terms(result.answer, result.context_text)
        if case.expected_facts and scores.get("fact_recall", 1.0) < 1.0:
            # Reported, not a pass/fail check: labels come from the dataset, not the answer.
            report["missing_facts"] = missing_facts(result.answer, case.expected_facts)
    return evaluations, report


async def run_benchmark() -> dict:
    pipeline = RAGPipeline(
        ai_provider=MockAIProvider(),
        embedding_provider=MockEmbeddingProvider(),
        index=VectorIndex(),
    )
    pipeline.bootstrap_registered_domains(domain_registry)

    dataset = get_evaluation_dataset()
    if not dataset:
        raise RuntimeError("RAG evaluation dataset is empty; refusing to approve the quality gate.")

    results = []
    case_reports = []

    for case in dataset:
        result = await query_case(pipeline, case)
        evaluations, case_report = score_case(case, result)
        results.append(evaluations)
        case_reports.append(case_report)

    metrics = aggregate_rag_benchmark(results)
    failed = sum(1 for case in case_reports if not case["passed"])
    total = len(case_reports)
    passed = total - failed
    aggregate_pass = all(metrics[name] >= threshold for name, threshold in STRICT_THRESHOLDS.items())
    return {
        "total_queries": total,
        "passed_queries": passed,
        "failed_queries": failed,
        "skipped_queries": 0,
        "metrics": metrics,
        "thresholds": STRICT_THRESHOLDS,
        "aggregate_gate_passed": aggregate_pass,
        "metadata": {
            "mode": "HERMETIC_OFFLINE_MOCK",
            "dataset": "RAG_EVALUATION_DATASET",
            "revision": os.environ.get("GITHUB_SHA", "local-unresolved"),
            "evaluated_at": datetime.now(timezone.utc).isoformat(),
            "external_provider_calls": False,
            "context_relevance_method": "annotated_required_keywords_overlap_for_supported_queries",
            "embedding_provider": "mock_hashed_terms",
            "metric_methods": METRIC_METHODS,
            "reported_not_gated": [
                "term_groundedness",
                "fact_recall",
                "retrieval_recall_at_k",
                "retrieval_mrr",
                "hallucination_rate",
            ],
        },
        "cases": case_reports,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output-json",
        default="test-results/rag-eval-report.json",
        help="Path for the machine-readable RAG benchmark report",
    )
    args = parser.parse_args()

    report = asyncio.run(run_benchmark())
    output = Path(args.output_json)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    print(f"RAG benchmark report written to: {output}")
    print(
        json.dumps(
            {
                "revision": report["metadata"]["revision"],
                "total_queries": report["total_queries"],
                "passed_queries": report["passed_queries"],
                "failed_queries": report["failed_queries"],
                "metrics": report["metrics"],
                "thresholds": report["thresholds"],
                "aggregate_gate_passed": report["aggregate_gate_passed"],
                "cases": report["cases"],
            },
            indent=2,
        )
    )

    return (
        0
        if (
            report["total_queries"] > 0
            and report["failed_queries"] == 0
            and report["aggregate_gate_passed"]
            and all(report["metrics"][name] >= threshold for name, threshold in STRICT_THRESHOLDS.items())
        )
        else 1
    )


if __name__ == "__main__":
    raise SystemExit(main())
