"""Hallucination rate in the RAG evaluation (gap review S12).

rag_dataset.py promised a hallucination rate that nothing computed. It is now
claims not supported by the retrieved context / total claims, using the
claim-level groundedness rules (check_claims, PR #151), pooled over the
benchmark and reported (not gated). No live model is called.
"""

import asyncio

from evaluation import (
    ClaimTally,
    Evaluation,
    aggregate_rag_benchmark,
    evaluate_rag_result,
    groundedness,
    hallucination_rate,
)
from rag import DocumentChunk, RAGQueryResult
from rag_dataset import get_evaluation_dataset
from run_rag_benchmark import run_benchmark, score_case

CTX = (
    "Standard checked baggage up to 23kg costs 35 EUR per bag. Additional pieces cost 45 EUR per piece. "
    "For flight delays of four hours or more, compensation eligibility is assessed under the carrier policy."
)


def test_rate_counts_claims_the_context_does_not_support():
    answer = (
        "Standard checked baggage up to 23kg costs 35 EUR per bag. "
        "Additional pieces cost 45 EUR per piece. "
        "Pets travel free in the cabin on all routes. "
        "Compensation eligibility is assessed under the carrier policy."
    )
    result = hallucination_rate(answer, CTX)
    assert isinstance(result, ClaimTally)
    assert (result.unsupported_claims, result.total_claims) == (1, 4)
    assert result.score == 0.25
    # Same claim rules as claim-level groundedness: the two always add up to 1.
    assert result.score == round(1 - groundedness(answer, CTX).score, 4)


def test_wrong_number_is_a_hallucinated_claim():
    result = hallucination_rate("Additional pieces cost 55 EUR per piece.", CTX)
    assert (result.unsupported_claims, result.total_claims) == (1, 1)
    assert result.score == 1.0
    assert result.passed is False


def test_abstention_sentences_are_not_claims():
    answer = "Additional pieces cost 45 EUR per piece. The context does not specify the pet policy."
    result = hallucination_rate(answer, CTX)
    assert (result.unsupported_claims, result.total_claims) == (0, 1)


def test_refusal_makes_no_claims():
    result = hallucination_rate("No relevant domain knowledge was found.", "", is_refusal=True)
    assert (result.score, result.unsupported_claims, result.total_claims) == (0.0, 0, 0)


def test_answer_without_any_context_is_fully_hallucinated():
    result = hallucination_rate("Pets travel free in the cabin on all routes.", "")
    assert result.score == 1.0


def test_evaluate_rag_result_always_reports_hallucination_rate():
    chunk = DocumentChunk(document_id="AIRLINE-BAGGAGE-01", chunk_id="AIRLINE-BAGGAGE-01#chunk_0", text=CTX)
    answered = evaluate_rag_result(
        question="bag fees",
        answer="Additional pieces cost 45 EUR per piece. Pets fly free.",
        context_text=CTX,
        retrieved_chunks=[chunk],
        citations=[],
        is_refusal=False,
    )
    refused = evaluate_rag_result(
        question="time travel",
        answer="No relevant domain knowledge was found.",
        context_text="",
        retrieved_chunks=[],
        citations=[],
        is_refusal=True,
        should_refuse=True,
    )
    assert answered["hallucination_rate"].score == 0.5
    assert refused["hallucination_rate"].total_claims == 0


def test_aggregate_pools_claims_instead_of_averaging_case_rates():
    one_bad_claim = {"hallucination_rate": ClaimTally("hallucination_rate", 1.0, False, "", 1, 1)}
    nine_good_claims = {"hallucination_rate": ClaimTally("hallucination_rate", 0.0, True, "", 0, 9)}
    metrics = aggregate_rag_benchmark([one_bad_claim, nine_good_claims])
    assert metrics["hallucination_rate"] == 0.1  # 1 of 10 claims, not the mean 0.5 of the case rates
    assert (metrics["hallucinated_claims"], metrics["total_claims"]) == (1, 10)


def test_aggregate_leaves_hallucination_rate_out_when_no_case_has_a_tally():
    plain = {k: Evaluation(k, 1.0, True, "") for k in ("groundedness", "context_relevance")}
    assert "hallucination_rate" not in aggregate_rag_benchmark([plain])


def test_score_case_reports_a_hallucinating_answer_per_case():
    case = next(c for c in get_evaluation_dataset() if c.id == "RAG-HAL-01")
    chunk = DocumentChunk(document_id="DOC", chunk_id="DOC#chunk_0", text=CTX)
    result = RAGQueryResult(
        question=case.query,
        answer="Pets travel free in the cabin on all routes.",
        context_text=CTX,
        retrieved_chunks=[chunk],
        citations=["DOC#chunk_0"],
        similarity_scores=[0.5],
        model="stub",
        provider="stub",
        latency_ms=0,
    )
    _evaluations, report = score_case(case, result)
    assert report["scores"]["hallucination_rate"] == 1.0


def test_hermetic_benchmark_reports_the_hallucination_rate():
    report = asyncio.run(run_benchmark())
    metrics = report["metrics"]
    assert metrics["total_claims"] > 0
    assert metrics["hallucination_rate"] == round(metrics["hallucinated_claims"] / metrics["total_claims"], 4)
    assert "hallucination_rate" in report["metadata"]["reported_not_gated"]
    assert "hallucination_rate" in report["metadata"]["metric_methods"]
    assert "hallucination_rate" not in report["thresholds"]  # reported, not gated
