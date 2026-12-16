"""Required-keyword equivalents in the RAG benchmark (rag_dataset + score_case).

A required keyword may list equivalent forms (exact abbreviation expansions or
inflections of the same word). These tests check that true equivalents pass,
unrelated words still fail, Unicode hyphens are normalised, diagnostics keep the
canonical name, and the hermetic benchmark still passes. No live model is called.
"""

import asyncio
import dataclasses
import re

import pytest

from app.core.ai_provider import MockAIProvider, MockEmbeddingProvider
from domain_registry import domain_registry
from rag import RAGPipeline, VectorIndex
from rag_dataset import (
    get_evaluation_dataset,
    keyword_forms,
    keyword_label,
    keyword_present,
)
from run_rag_benchmark import query_case, run_benchmark, score_case

CASES = {case.id: case for case in get_evaluation_dataset()}
NB_HYPHEN = "‑"  # non-breaking hyphen, as emitted by some models


def _keyword(case_id: str, label: str):
    for keyword in CASES[case_id].required_keywords:
        if keyword_label(keyword) == label:
            return keyword
    raise AssertionError(f"{case_id} has no required keyword {label!r}")


# --- keyword_present: equivalents accepted ---------------------------------


@pytest.mark.parametrize(
    "case_id, label, answer",
    [
        ("RAG-DOM-TC-01", "fup", "Under the 5G Fair Usage Policy, speeds drop after 50GB."),
        ("RAG-DOM-TC-01", "fup", "The FUP caps unthrottled data at 50GB."),
        ("RAG-DOM-TC-01", "throttling", "Speeds are throttled to 128 kbps."),
        ("RAG-DOM-TC-01", "throttling", "Throttling reduces bandwidth to 128 kbps."),
        ("RAG-DOM-TC-01", "throttling", "The operator will throttle the line."),
        ("RAG-STD-02", "de-identification", "Under the Safe Harbor de-identification method..."),
        ("RAG-STD-02", "de-identification", "A record is de-identified once 18 identifiers are removed."),
        ("RAG-STD-02", "de-identification", "Records must be deidentified before sharing."),
        ("RAG-STD-02", "de-identification", f"Safe Harbor de{NB_HYPHEN}identification removes 18 identifiers."),
        ("RAG-STD-02", "de-identification", "Safe Harbor de‐identified data (U+2010 hyphen)."),
        ("RAG-CIT-01", "ancillaries", "Airline ancillaries are defined in NDC 21.3."),
        ("RAG-CIT-01", "ancillaries", "Ancillary offers are defined by NDC 21.3."),
        ("RAG-DOM-EC-01", "rma", "RMA approval is required within 30 days."),
        ("RAG-DOM-EC-01", "rma", "Return Merchandise Authorization is required within 30 days."),
    ],
)
def test_true_equivalents_pass(case_id, label, answer):
    assert keyword_present(_keyword(case_id, label), answer)


# --- keyword_present: unrelated words still fail ---------------------------


@pytest.mark.parametrize(
    "case_id, label, answer",
    [
        # "unthrottled" is the opposite of throttling and must not satisfy the stem.
        ("RAG-DOM-TC-01", "throttling", "You get 50GB of unthrottled data."),
        ("RAG-DOM-TC-01", "throttling", "Speeds are reduced to 128 kbps."),
        ("RAG-DOM-TC-01", "fup", "Under the Fair Use rules, speeds drop after 50GB."),
        ("RAG-DOM-TC-01", "fup", "Under the usage policy, speeds drop after 50GB."),
        ("RAG-STD-02", "de-identification", "Identifiers must be removed before sharing."),
        ("RAG-STD-02", "de-identification", "The data is anonymised before sharing."),
        ("RAG-STD-02", "de-identification", "Patient identification is required."),
        ("RAG-CIT-01", "ancillaries", "Seat selection is defined by NDC 21.3."),
        ("RAG-DOM-EC-01", "rma", "Returns are accepted within 30 days."),
        ("RAG-DOM-EC-01", "rma", "Merchandise must be returned with authorization."),
        ("RAG-DOM-EC-01", "refund", "Returns are accepted within 30 days."),
        ("RAG-PARA-01", "allowance", "No, a second suitcase costs extra."),
        # Number forms match whole numbers only.
        ("RAG-DOM-FT-01", "kyc", "Tier 1 has an $11,000 daily limit."),
        ("RAG-DOM-FT-01", "kyc", "Tier 1 has a $1,000.50 daily limit."),
        ("RAG-DOM-FT-01", "kyc", "Tier 1 has a $10,000 daily limit."),
        ("RAG-DOM-TC-01", "data", "Speeds drop after 150GB."),
        ("RAG-DOM-TC-01", "data", "Speeds drop after 150 GB."),
        ("RAG-PARA-01", "allowance", "No, it costs 145 EUR."),
    ],
)
def test_unrelated_words_still_fail(case_id, label, answer):
    assert not keyword_present(_keyword(case_id, label), answer)


def test_plain_string_keywords_keep_substring_semantics():
    assert keyword_present("kyc", "KYC Tier 1 has a $1,000 limit.")
    assert not keyword_present("kyc", "Tier 1 has a $1,000 limit.")
    assert keyword_forms("kyc") == ("kyc",)


def test_hyphen_normalisation_applies_to_plain_keywords():
    assert keyword_present("de-identification", f"de{NB_HYPHEN}identification")
    assert keyword_present("de-identification", "de–identification")  # en dash


def test_stem_forms_match_only_at_word_start():
    assert keyword_present(("throttling", "throttl*"), "THROTTLED to 128 kbps")
    assert not keyword_present(("throttling", "throttl*"), "unthrottled quota")


@pytest.mark.parametrize("bad", [(), [""], ("*",), ("ok", 3)])
def test_empty_or_invalid_forms_rejected(bad):
    with pytest.raises(ValueError):
        keyword_forms(bad)


def test_every_dataset_keyword_is_well_formed():
    for case in CASES.values():
        for keyword in case.required_keywords:
            forms = keyword_forms(keyword)
            # A proximity form "A ~N B" is labelled "A B".
            parts = re.split(r"\s+~\d+\s+", forms[0])
            assert keyword_label(keyword) == " ".join(part.rstrip("*") for part in parts)
            assert not forms[0].endswith("*"), "canonical form must be a full word"


# --- reworded questions ask for the terms they require ---------------------


def test_ec01_question_asks_for_the_refund_it_requires():
    assert "refund" in CASES["RAG-DOM-EC-01"].query.lower()


def test_paraphrase_question_does_not_echo_its_keyword():
    assert "allowance" not in CASES["RAG-PARA-01"].query.lower()


@pytest.mark.parametrize(
    "case_id, label, answer",
    [
        ("RAG-DOM-FT-01", "kyc", "Tier 1 Basic has a $1,000 daily transfer ceiling."),
        ("RAG-DOM-FT-01", "kyc", "Under Know Your Customer rules, Tier 1 is capped."),
        ("RAG-DOM-TC-01", "data", "Speeds drop to 128 kbps after 50GB."),
        ("RAG-DOM-TC-01", "data", "Speeds drop to 128 kbps after 50 GB."),
        ("RAG-STD-02", "18 identifiers", "Safe Harbor removes eighteen identifiers."),
        ("RAG-STD-02", "18 identifiers", "18 direct identifiers must be removed."),
        ("RAG-PARA-01", "allowance", "No, an additional piece costs 45 EUR."),
        ("RAG-PARA-01", "allowance", "Only one checked bag is allowed free."),
    ],
)
def test_equivalent_forms_pass(case_id, label, answer):
    assert keyword_present(_keyword(case_id, label), answer)


# --- score_case: diagnostics and end-to-end behaviour -----------------------


@pytest.fixture(scope="module")
def base_results():
    async def collect():
        pipeline = RAGPipeline(
            ai_provider=MockAIProvider(),
            embedding_provider=MockEmbeddingProvider(),
            index=VectorIndex(),
        )
        pipeline.bootstrap_registered_domains(domain_registry)
        ids = ("RAG-DOM-TC-01", "RAG-STD-02", "RAG-DOM-EC-01", "RAG-PARA-01")
        return {case_id: await query_case(pipeline, CASES[case_id]) for case_id in ids}

    return asyncio.run(collect())


def _keyword_failures(case_id, base_results, answer):
    result = dataclasses.replace(base_results[case_id], answer=answer)
    _, report = score_case(CASES[case_id], result)
    return [name for name in report["failed_checks"] if name.startswith("required_keyword:")]


def test_score_case_accepts_expanded_and_inflected_forms(base_results):
    answer = (
        "Under the 5G Fair Usage Policy, once you exceed 50GB of data in a billing cycle "
        "speeds are throttled to 128 kbps."
    )
    assert _keyword_failures("RAG-DOM-TC-01", base_results, answer) == []


def test_score_case_handles_unicode_hyphen(base_results):
    answer = f"Under the HIPAA Safe Harbor de{NB_HYPHEN}identification method, 18 direct identifiers must be removed."
    assert _keyword_failures("RAG-STD-02", base_results, answer) == []


def test_score_case_failure_names_use_first_form(base_results):
    answer = "Unthrottled data is 50GB per cycle."
    assert _keyword_failures("RAG-DOM-TC-01", base_results, answer) == [
        "required_keyword:fup",
        "required_keyword:throttling",
    ]


def test_score_case_still_requires_refund_and_allowance(base_results):
    assert _keyword_failures("RAG-DOM-EC-01", base_results, "RMA returns are accepted within 30 calendar days.") == [
        "required_keyword:refund"
    ]
    assert _keyword_failures("RAG-PARA-01", base_results, "No. Additional baggage pieces cost extra.") == [
        "required_keyword:allowance"
    ]


def test_hermetic_benchmark_still_passes():
    report = asyncio.run(run_benchmark())
    assert report["total_queries"] == len(CASES)
    assert report["failed_queries"] == 0, [c for c in report["cases"] if not c["passed"]]
    assert report["aggregate_gate_passed"]
