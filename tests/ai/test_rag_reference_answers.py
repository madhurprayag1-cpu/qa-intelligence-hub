"""Reference answers, fact recall, claim-level groundedness and rank-aware retrieval.

Gap review M12: the RAG benchmark had no reference answers, groundedness was word
overlap only, and retrieval was never scored against gold documents. These tests
pin the dataset's gold labels to the corpus text and check each new metric on tiny
hand-made examples. No live model is called.
"""

import asyncio

import pytest

import run_live_llm_eval as live
from calibration_set import calibration_set
from domain_registry import domain_registry
from evaluation import (
    Evaluation,
    aggregate_rag_benchmark,
    check_claims,
    evaluate_rag_result,
    fact_recall,
    groundedness,
    missing_facts,
    rank_retrieval_metrics,
    split_claims,
    term_groundedness,
    unsupported_claim_count,
)
from rag_dataset import RAGBenchmarkCase, get_evaluation_dataset, keyword_label, keyword_present
from run_rag_benchmark import RETRIEVAL_K, run_benchmark, score_case
from rag import DocumentChunk, RAGQueryResult

DATASET = get_evaluation_dataset()
ANSWERABLE = [c for c in DATASET if not c.expected_refusal]
REFUSALS = [c for c in DATASET if c.expected_refusal]


def _corpus() -> dict:
    return {
        doc["document_id"]: doc["text"] for pack in domain_registry.list_domains() for doc in pack.rag_docs_provider()
    }


CORPUS = _corpus()


# --- Dataset: every case has a reference answer tied to the corpus -----------------


@pytest.mark.parametrize("case", DATASET, ids=lambda c: c.id)
def test_every_case_has_a_reference_answer(case):
    assert len(case.reference_answer.strip()) >= 40


@pytest.mark.parametrize("case", ANSWERABLE, ids=lambda c: c.id)
def test_answerable_cases_have_facts_and_a_gold_document(case):
    assert case.expected_facts, "an answerable case needs reference facts for fact_recall"
    assert case.relevant_document_ids == [case.expected_doc_citation]
    assert case.expected_doc_citation in CORPUS


@pytest.mark.parametrize("case", REFUSALS, ids=lambda c: c.id)
def test_refusal_cases_have_no_facts_or_gold_documents(case):
    assert case.expected_facts == []
    assert case.relevant_document_ids == []
    assert case.reference_answer.startswith("Refuse")


@pytest.mark.parametrize("case", ANSWERABLE, ids=lambda c: c.id)
def test_every_reference_fact_is_in_the_corpus_document_and_the_reference(case):
    document = CORPUS[case.expected_doc_citation]
    for fact in case.expected_facts:
        label = keyword_label(fact)
        assert keyword_present(fact, document), f"{case.id}: fact {label!r} is not in {case.expected_doc_citation}"
        assert keyword_present(fact, case.reference_answer), f"{case.id}: fact {label!r} missing from reference"


@pytest.mark.parametrize("case", ANSWERABLE, ids=lambda c: c.id)
def test_reference_answer_is_grounded_in_its_document(case):
    result = groundedness(case.reference_answer, CORPUS[case.expected_doc_citation])
    assert result.score == 1.0, result.reason
    assert fact_recall(case.reference_answer, case.expected_facts).score == 1.0


# --- fact_recall --------------------------------------------------------------------

FACTS = [("8kg", "8 kg"), ("35 eur", "35eur"), "45 eur"]


def test_fact_recall_counts_stated_facts():
    answer = "Cabin bags up to 8 kg are free; checked bags cost 35 EUR."
    result = fact_recall(answer, FACTS)
    assert result.metric == "fact_recall"
    assert result.score == round(2 / 3, 4)
    assert missing_facts(answer, FACTS) == ["45 eur"]


def test_fact_recall_matches_numbers_whole():
    assert fact_recall("Checked bags cost 135 EUR and 18kg.", FACTS).score == 0.0


def test_fact_recall_full_and_empty():
    assert fact_recall("8kg cabin, 35 EUR checked, 45 EUR extra.", FACTS).score == 1.0
    empty = fact_recall("anything", [])
    assert (empty.score, empty.passed) == (1.0, True)


# --- claim-level groundedness ---------------------------------------------------------

CTX = (
    "Standard checked baggage up to 23kg costs 35 EUR per bag. Additional pieces cost 45 EUR per piece. "
    "For flight delays of four hours or more, compensation eligibility is assessed under the carrier policy."
)


def test_one_invented_sentence_costs_a_whole_claim():
    answer = (
        "Checked baggage up to 23kg costs 35 EUR per bag. "
        "Additional pieces cost 45 EUR per piece. "
        "Gold members fly free to Mars."
    )
    assert groundedness(answer, CTX).score == round(2 / 3, 4)
    assert groundedness(answer, CTX).passed is False
    assert unsupported_claim_count(answer, CTX) == 1


def test_claim_level_is_stricter_than_term_overlap_on_a_padded_answer():
    padded = (
        "Checked baggage up to 23kg costs 35 EUR per bag, per bag, per piece, additional pieces 45 EUR. "
        "Unicorns ride free."
    )
    assert term_groundedness(padded, CTX).passed is True
    assert groundedness(padded, CTX).passed is False


def test_numbers_must_match_exactly():
    result = groundedness("Checked baggage up to 23kg costs 36 EUR per bag.", CTX)
    assert result.score == 0.0
    assert "numbers not in context: 36" in result.reason


def test_small_numbers_match_their_word_form():
    assert groundedness("Delays of 4 hours or more are assessed under the carrier policy.", CTX).score == 1.0


def test_negation_must_be_in_the_context():
    result = groundedness("Additional pieces do not cost 45 EUR per piece.", CTX)
    assert result.score == 0.0
    assert "negations not in context: not" in result.reason


def test_abstention_sentence_is_not_scored():
    answer = "Additional pieces cost 45 EUR per piece. The context does not specify a weight limit for them."
    result = groundedness(answer, CTX)
    assert result.score == 1.0
    assert "1 abstention" in result.reason
    assert [c.abstention for c in check_claims(answer, CTX)] == [False, True]


def test_domain_negation_without_meta_noun_is_still_a_claim():
    assert groundedness("Additional pieces do not include a fee.", CTX).score == 0.0


TIER_CTX = "Tier 1 accounts have a daily transfer limit of 5,000 EUR. Tier 2 accounts have a daily limit of 20,000 EUR."


def test_abstention_with_an_invented_number_is_scored():
    answer = "The context does not specify the Tier 3 limit, but it is $100,000 daily."
    result = groundedness(answer, TIER_CTX)
    assert result.score == 0.0
    assert "numbers not in context: 100000" in result.reason
    assert [c.abstention for c in check_claims(answer, TIER_CTX)] == [False]
    # Without the invented number it is still an abstention.
    assert check_claims("The context does not specify the Tier 3 limit.", TIER_CTX)[0].abstention is True


def test_negation_forms_are_one_group():
    ctx = "Opened software is non-returnable."
    for answer in (
        "Opened software isn't returnable.",
        "Opened software won't be returnable.",
        "Opened software is not returnable.",
    ):
        assert groundedness(answer, ctx).score == 1.0, answer
    result = groundedness("Opened software isn't returnable.", "Opened software is returnable.")
    assert result.score == 0.0
    assert "negations not in context: isn" in result.reason


def test_negation_in_another_context_sentence_does_not_hide_a_flipped_claim():
    claim = "SSNs must never be masked in exports."
    # No negation anywhere in the context: the flipped claim is caught.
    assert groundedness(claim, "SSNs must be masked in all exports.").score == 0.0
    # A "not" in another context sentence no longer hides it: the sentence that
    # supports the claim is positive, so the polarity is flipped.
    ctx = "SSNs must be masked in all exports. Records are not shared with third parties."
    result = groundedness(claim, ctx)
    assert result.score == 0.0
    assert "1 claims with negation flipped" in result.reason
    assert check_claims(claim, ctx)[0].negation_flipped is True
    # The negated claim that matches its own context sentence stays grounded.
    assert groundedness("Records are not shared with third parties.", ctx).score == 1.0


@pytest.mark.parametrize(
    "answer, ctx, grounded",
    [
        # Dropped "non-" / "not": flipped.
        ("Basic Economy fares are refundable.", "Basic Economy fares are non-refundable.", False),
        ("Roaming data is included in the plan.", "The plan has 100GB. Roaming data is not included.", False),
        # Same polarity on both sides: grounded.
        ("Basic Economy fares cannot be refunded.", "Basic Economy fares are non-refundable.", True),
        ("Roaming data is not included in the plan.", "The plan has 100GB. Roaming data is not included.", True),
        # A contrast word splits one context sentence into clauses of opposite polarity.
        ("Calls are included.", "Calls are included, but roaming data is not.", True),
        (
            "Basic fares are not refundable, but Flex fares can be refunded in full.",
            "Basic fares are non-refundable. Flex fares can be refunded in full.",
            True,
        ),
        # One shared term is too little to judge polarity: the negation group rule applies.
        ("Pets travel free.", "Pets are welcome. Seats are not assigned. Travel is free.", True),
    ],
)
def test_answer_polarity_must_match_the_supporting_context_clause(answer, ctx, grounded):
    assert groundedness(answer, ctx).passed is grounded, groundedness(answer, ctx).reason


def test_leading_yes_no_is_polarity_not_a_claim():
    assert groundedness("No. Additional pieces cost 45 EUR per piece.", CTX).score == 1.0
    assert groundedness("No, additional pieces cost 45 EUR per piece.", CTX).score == 1.0


def test_split_claims_keeps_decimals_and_abbreviations_together():
    assert split_claims(
        "NDC 21.3 defines offers, e.g., seats. Codes (e.g. SALA) apply; IBAN is mandatory.\n- BIC too"
    ) == [
        "NDC 21.3 defines offers, e.g., seats.",
        "Codes (e.g. SALA) apply",
        "IBAN is mandatory.",
        "BIC too",
    ]


def test_groundedness_edge_cases():
    assert groundedness("", CTX).score == 0.0
    assert groundedness("Costs 35 EUR.", "").score == 0.0
    meta_only = groundedness("Based on the provided context.", CTX)
    assert (meta_only.score, meta_only.passed) == (1.0, True)


# --- rank-aware retrieval -------------------------------------------------------------


def test_rank_metrics_relevant_document_second():
    assert rank_retrieval_metrics(["B"], ["A", "B", "C"], k=3) == {"recall_at_k": 1.0, "mrr": 0.5}


def test_rank_metrics_counts_a_document_once_across_chunks():
    # Two chunks of A push nothing: B is still the second distinct document.
    assert rank_retrieval_metrics(["B"], ["A", "A", "B"], k=2) == {"recall_at_k": 1.0, "mrr": 0.5}


def test_rank_metrics_miss_and_cutoff():
    assert rank_retrieval_metrics(["Z"], ["A", "B"], k=3) == {"recall_at_k": 0.0, "mrr": 0.0}
    assert rank_retrieval_metrics(["C"], ["A", "B", "C"], k=2) == {"recall_at_k": 0.0, "mrr": 0.0}
    assert rank_retrieval_metrics(["A", "C"], ["A", "B", "C"], k=3) == {"recall_at_k": 1.0, "mrr": 1.0}
    assert rank_retrieval_metrics(["A", "C"], ["B", "A"], k=3) == {"recall_at_k": 0.5, "mrr": 0.5}


def test_rank_metrics_reject_bad_input():
    with pytest.raises(ValueError):
        rank_retrieval_metrics(["A"], ["A"], k=0)
    with pytest.raises(ValueError):
        rank_retrieval_metrics([], ["A"], k=3)


# --- evaluate / aggregate / score_case ---------------------------------------------


def _chunk(doc_id: str, text: str = CTX) -> DocumentChunk:
    return DocumentChunk(document_id=doc_id, chunk_id=f"{doc_id}#chunk_0", text=text)


def test_evaluate_adds_reported_metrics_only_when_labelled():
    chunks = [_chunk("OTHER-01"), _chunk("AIRLINE-BAGGAGE-01")]
    common = dict(
        question="q",
        answer="Additional pieces cost 45 EUR per piece.",
        context_text=CTX,
        retrieved_chunks=chunks,
        citations=[],
        is_refusal=False,
    )
    plain = evaluate_rag_result(**common)
    assert set(plain) == {
        "groundedness",
        "context_relevance",
        "citation_accuracy",
        "truthful_refusal",
        "term_groundedness",
        "hallucination_rate",
    }
    labelled = evaluate_rag_result(
        **common, expected_facts=["45 eur", "23kg"], relevant_document_ids=["AIRLINE-BAGGAGE-01"]
    )
    assert labelled["fact_recall"].score == 0.5
    assert labelled["retrieval_recall_at_k"].score == 1.0
    assert labelled["retrieval_mrr"].score == 0.5


def test_aggregate_keeps_gated_keys_and_averages_reported_ones_over_labelled_cases():
    labelled = {
        k: Evaluation(k, 1.0, True, "")
        for k in ("groundedness", "context_relevance", "citation_accuracy", "truthful_refusal")
    }
    labelled["fact_recall"] = Evaluation("fact_recall", 0.5, True, "")
    refusal = {
        k: Evaluation(k, 1.0, True, "")
        for k in ("groundedness", "context_relevance", "citation_accuracy", "truthful_refusal")
    }
    metrics = aggregate_rag_benchmark([labelled, refusal])
    assert metrics["fact_recall"] == 0.5  # the refusal case does not dilute it
    assert "retrieval_mrr" not in metrics
    assert aggregate_rag_benchmark([]) == {
        "groundedness": 1.0,
        "context_relevance": 1.0,
        "citation_accuracy": 1.0,
        "truthful_refusal": 1.0,
    }


def _result(case: RAGBenchmarkCase, answer: str) -> RAGQueryResult:
    chunk = _chunk(case.expected_doc_citation, CORPUS[case.expected_doc_citation])
    return RAGQueryResult(
        question=case.query,
        answer=answer,
        context_text=chunk.text,
        retrieved_chunks=[chunk],
        citations=[f"{case.expected_doc_citation}#chunk_0"],
        similarity_scores=[0.5],
        model="stub",
        provider="stub",
        latency_ms=0,
    )


def test_missing_facts_are_reported_but_do_not_change_pass_fail():
    case = next(c for c in DATASET if c.id == "RAG-DOM-TC-01")
    # States the required keywords and is grounded, but leaves out the 128 kbps and 480p facts.
    answer = "Under the Fair Usage Policy (FUP), throttling applies once data use exceeds 50GB per billing cycle."
    evaluations, report = score_case(case, _result(case, answer))
    assert report["passed"] is True
    assert report["scores"]["fact_recall"] == round(1 / 3, 4)
    assert report["missing_facts"] == ["128 kbps", "480p"]
    assert report["scores"]["retrieval_recall_at_k"] == 1.0
    assert "fact_recall" not in report["failed_checks"]


def test_per_case_check_uses_term_groundedness_and_reports_claim_level_alongside():
    case = next(c for c in DATASET if c.id == "RAG-DOM-TC-01")
    # One invented sentence: claim level 3/4 is below the case's 0.8, term overlap is not.
    answer = case.reference_answer + " Unicorns ride free."
    _, report = score_case(case, _result(case, answer))
    assert report["scores"]["groundedness"] == 0.75 < case.min_groundedness
    assert report["scores"]["term_groundedness"] >= case.min_groundedness
    assert report["passed"] is True and "min_groundedness" not in report["failed_checks"]
    assert report["min_groundedness"] == case.min_groundedness
    assert report["min_groundedness_metric"] == "term_groundedness"


def test_failure_reason_names_the_per_case_groundedness_metric():
    case = {
        "id": "RAG-X",
        "failed_checks": ["min_groundedness"],
        "min_groundedness": 0.8,
        "min_groundedness_metric": "term_groundedness",
        "scores": {"groundedness": 0.5, "term_groundedness": 0.7},
    }
    assert live._failure_reason(case) == "RAG-X: term_groundedness 0.7 < 0.8"


def test_reference_answer_scores_full_marks_through_score_case():
    for case in ANSWERABLE:
        _, report = score_case(case, _result(case, case.reference_answer))
        assert report["scores"]["fact_recall"] == 1.0, case.id
        assert report["scores"]["groundedness"] == 1.0, case.id
        assert "missing_facts" not in report


def test_hermetic_benchmark_reports_new_metrics():
    report = asyncio.run(run_benchmark())
    metrics = report["metrics"]
    for name in ("term_groundedness", "fact_recall", "retrieval_recall_at_k", "retrieval_mrr"):
        assert 0.0 <= metrics[name] <= 1.0
    # The hashed-term retriever ranks every gold document first on this dataset.
    assert metrics["retrieval_recall_at_k"] == 1.0 and metrics["retrieval_mrr"] == 1.0
    assert report["metadata"]["embedding_provider"] == "mock_hashed_terms"
    assert report["metadata"]["metric_methods"]["retrieval"].endswith(f"at_{RETRIEVAL_K}_and_mrr_vs_expected_doc")
    assert report["aggregate_gate_passed"] is True and report["failed_queries"] == 0


def test_live_markdown_lists_reported_metrics_without_gating_them():
    report = {
        "status": "passed",
        "reason": "All thresholds met",
        "provider": "gemini",
        "model": "m",
        "budget_usd": 0.25,
        "metadata": {"revision": "r"},
        "evaluated_cases": 1,
        "total_cases": 1,
        "passed_cases": 1,
        "not_run_cases": [],
        "cases": [],
        "usage": {"model_calls": 1, "cost_usd_est": 0.0, "latency_p50_ms": 1, "latency_p95_ms": 1},
        "thresholds": {"groundedness": {"threshold": 0.6, "actual": 1.0, "passed": True}},
        "metrics": {"groundedness": 1.0, "fact_recall": 0.75, "retrieval_mrr": 1.0},
    }
    markdown = live.render_markdown(report)
    assert "Reported, not gated: fact_recall 0.75, retrieval_mrr 1.0." in markdown
    assert "fact_recall" not in live.METRICS


@pytest.mark.parametrize("item_id", ["CAL-16", "CAL-17", "CAL-18"])
def test_flipped_negation_calibration_items_are_not_grounded(item_id):
    # The answer drops (CAL-16/17) or adds (CAL-18) the negation of the context
    # sentence that supports it: "refundable" vs "non-refundable", "is included"
    # vs "is not included".
    item = next(i for i in calibration_set() if i.id == item_id)
    result = groundedness(item.answer, item.context)
    assert result.score == 0.0 and result.passed is False, result.reason
