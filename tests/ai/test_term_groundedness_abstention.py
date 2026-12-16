"""W22 LE1: term-level groundedness and the RAG-STD-02 keyword (nightly run 49825345551).

RAG-DOM-FT-01 failed 5 of 5 Gemini runs because the per-case check (term_groundedness)
counted "not", "only" and "identifies" in "the context does not specify a Tier 3 limit;
it only identifies them as corporate" as unsupported claim terms. That answer is the
truthful one (the KYC document gives no Tier 3 limit) and the claim-level check already
leaves such abstention sentences out. RAG-STD-02 failed 5 of 5 runs on the keyword
"hipaa", which only echoed the question. Hermetic: no model, no network.
"""

import asyncio
import dataclasses

import pytest

from app.core.ai_provider import MockAIProvider, MockEmbeddingProvider
from domain_registry import domain_registry
from evaluation import check_claims, groundedness, term_groundedness, unsupported_terms
from rag import RAGPipeline, VectorIndex
from rag_dataset import get_evaluation_dataset
from run_rag_benchmark import query_case, score_case

CASES = {case.id: case for case in get_evaluation_dataset()}
KYC_CONTEXT = (
    "Customer onboarding enforces Anti-Money Laundering (AML) and Know Your Customer (KYC) compliance regulations. "
    "Onboarding is categorized into three verification tiers: Tier 1 Basic with a $1,000 daily transfer ceiling; "
    "Tier 2 Verified requiring tax identification and proof of address with a $25,000 daily limit; and Tier 3 "
    "Enhanced for corporate accounts."
)
TRUTHFUL_ANSWERS = [
    # Shapes of the answers the nightly runs flagged ("not, only", "not, only, identifies").
    "Tier 1 Basic accounts have a $1,000 daily transfer ceiling. Tier 3 Enhanced is for corporate accounts; "
    "the context does not specify a daily limit, it only identifies them as being for corporate accounts.",
    "Tier 1 Basic accounts have a $1,000 daily transfer ceiling. The context does not specify a limit for "
    "Tier 3. It only identifies Tier 3 as Enhanced for corporate accounts.",
    "Tier 1 Basic accounts have a daily transfer ceiling of $1,000. The provided context does not specify a "
    "daily transaction limit for Tier 3 Enhanced accounts, noting only that they are for corporate accounts.",
]


@pytest.mark.parametrize("answer", TRUTHFUL_ANSWERS)
def test_truthful_abstention_answers_are_term_grounded(answer):
    assert unsupported_terms(answer, KYC_CONTEXT) == []
    assert term_groundedness(answer, KYC_CONTEXT).score == 1.0
    assert term_groundedness(answer, KYC_CONTEXT).score >= CASES["RAG-DOM-FT-01"].min_groundedness
    assert groundedness(answer, KYC_CONTEXT).score == 1.0


@pytest.mark.parametrize(
    "answer, unsupported",
    [
        # A domain negation is still a claim term the context must hold.
        ("Tier 3 Enhanced accounts do not have a daily limit.", ["not"]),
        # A domain "only" is still a claim term.
        ("Only Tier 1 accounts have a daily limit of $1,000.", ["only"]),
        # A claim joined to an abstention by "but" is still scored.
        ("The context does not specify the Tier 3 limit, but it is unlimited for corporate accounts.", ["unlimited"]),
        # An "abstention" that states a number the context lacks is a claim.
        ("The context does not specify a Tier 3 limit of $100,000 daily.", ["not", "100000"]),
        # Without a meta noun it is a domain claim ("does not define"), not an abstention.
        ("Tier 3 does not define a corporate limit.", ["not", "define"]),
    ],
)
def test_claims_inside_or_beside_abstentions_are_still_scored(answer, unsupported):
    assert unsupported_terms(answer, KYC_CONTEXT) == unsupported
    assert term_groundedness(answer, KYC_CONTEXT).score < 1.0


# --- W22 LE1 review (PR 256): only the abstention itself is exempt -------------------------


@pytest.mark.parametrize(
    "answer, invented",
    [
        # Bot example: a claim joined to the abstention by "and".
        (
            "The context does not specify a Tier 3 limit and Tier 3 offers unlimited overdraft protection.",
            {"unlimited", "overdraft", "protection"},
        ),
        # The same claim joined by a comma (comma splice).
        (
            "The context does not specify a Tier 3 limit, Tier 3 offers unlimited overdraft protection.",
            {"unlimited", "overdraft", "protection"},
        ),
        # The claim before the abstention, joined by "and".
        (
            "Tier 3 offers unlimited overdraft protection and the context does not specify a daily limit.",
            {"unlimited", "overdraft", "protection"},
        ),
    ],
)
def test_a_claim_joined_to_an_abstention_by_and_or_a_comma_is_scored(answer, invented):
    assert invented <= set(unsupported_terms(answer, KYC_CONTEXT))
    assert term_groundedness(answer, KYC_CONTEXT).score < CASES["RAG-DOM-FT-01"].min_groundedness


def test_a_repeated_abstention_after_and_stays_exempt():
    # "and does not list ..." repeats the abstention; its subject (the context) was named
    # earlier in the clause, so its "not" is not a domain claim.
    answer = "The context does not specify a Tier 3 limit and does not list a Tier 3 fee."
    assert unsupported_terms(answer, KYC_CONTEXT) == []
    assert term_groundedness(answer, KYC_CONTEXT).score == 1.0


PLAN_CONTEXT = "The plan lists Basic and Premium. The policy covers domestic and international travel."


@pytest.mark.parametrize(
    "answer, unsupported",
    [
        # Bot example: "only lists" with the plan, not the source, as subject restricts the domain.
        ("The plan only lists Basic.", ["only"]),
        ("The plan lists only Basic.", ["only"]),
        # Brief examples: a restriction with a non-meta verb is a claim term.
        ("The policy only covers domestic travel.", ["only"]),
        ("The plan only applies to Basic.", ["only", "applies"]),
    ],
)
def test_a_domain_only_before_a_meta_verb_is_still_a_claim(answer, unsupported):
    assert unsupported_terms(answer, PLAN_CONTEXT) == unsupported
    assert term_groundedness(answer, PLAN_CONTEXT).score < 1.0


def test_the_plan_only_lists_basic_fails_a_080_case_floor_again():
    # Bot example: with "only" dropped the answer scored 1.0 and passed a 0.80 floor.
    result = term_groundedness("The plan only lists Basic.", "The plan lists Basic and Premium.")
    assert result.score < 0.80


@pytest.mark.parametrize(
    "answer",
    [
        "The context only lists Basic and Premium.",
        "The provided document only lists Basic and Premium.",
        "The context lists only Basic and Premium.",
        "The context does not give a price. It only lists Basic and Premium.",
        "The source does not give a price, noting only that the plan lists Basic and Premium.",
    ],
)
def test_only_with_the_source_as_subject_is_meta_language(answer):
    assert unsupported_terms(answer, PLAN_CONTEXT) == []
    assert groundedness(answer, PLAN_CONTEXT).score == 1.0


def test_a_pronoun_without_a_named_source_is_not_meta_language():
    # Nothing in the answer names the source, so "it" is the plan: the restriction is scored.
    assert unsupported_terms("It only lists Basic.", PLAN_CONTEXT) == ["only"]


def test_an_invented_sentence_next_to_an_abstention_still_fails_the_case_check():
    answer = (
        "The context does not specify a Tier 3 limit. Tier 3 Enhanced corporate accounts receive "
        "unlimited overdraft protection with instant approval."
    )
    score = term_groundedness(answer, KYC_CONTEXT).score
    assert score < CASES["RAG-DOM-FT-01"].min_groundedness
    assert {"unlimited", "overdraft", "protection", "instant", "approval"} <= set(
        unsupported_terms(answer, KYC_CONTEXT)
    )


def test_term_and_claim_level_use_one_abstention_rule():
    sentence = "The provided context does not mention a pet travel policy."
    assert [c.abstention for c in check_claims(sentence, KYC_CONTEXT)] == [True]
    assert unsupported_terms(sentence, KYC_CONTEXT) == []


# --- RAG-STD-02: the required keyword is the rule, not the question's echo ---------------------


@pytest.fixture(scope="module")
def std02_result():
    async def run():
        pipeline = RAGPipeline(
            ai_provider=MockAIProvider(), embedding_provider=MockEmbeddingProvider(), index=VectorIndex()
        )
        pipeline.bootstrap_registered_domains(domain_registry)
        return await query_case(pipeline, CASES["RAG-STD-02"])

    return asyncio.run(run())


def _keyword_failures(result, answer):
    _, report = score_case(CASES["RAG-STD-02"], dataclasses.replace(result, answer=answer))
    return [name for name in report["failed_checks"] if name.startswith("required_keyword:")]


def test_std02_full_rule_without_the_acts_name_passes(std02_result):
    answer = (
        "Under the Safe Harbor de-identification method, 18 explicit direct identifiers must be redacted, "
        "masked, or removed before clinical data is disseminated."
    )
    assert _keyword_failures(std02_result, answer) == []


def test_std02_naming_hipaa_without_the_rule_now_fails(std02_result):
    answer = "The HIPAA Safe Harbor de-identification rule governs medical records."
    assert _keyword_failures(std02_result, answer) == ["required_keyword:18 identifiers"]


def _std02_count_keyword():
    return next(k for k in CASES["RAG-STD-02"].required_keywords if any("18" in form for form in k))


def test_std02_number_matches_whole():
    from rag_dataset import keyword_present

    keyword = _std02_count_keyword()
    assert keyword_present(keyword, "Eighteen identifiers are removed.")
    assert not keyword_present(keyword, "Records older than 180 identifiers.")
    assert not keyword_present(keyword, "Section 1.18 identifiers apply.")


@pytest.mark.parametrize(
    "answer",
    [
        "18 identifiers must be removed.",
        "Under Safe Harbor, 18 explicit direct identifiers must be redacted.",
        "All 18 HIPAA identifiers are removed.",
        "Eighteen specific types of identifiers are removed.",
    ],
)
def test_std02_count_bound_to_identifiers_passes(answer):
    from rag_dataset import keyword_present

    assert keyword_present(_std02_count_keyword(), answer)


@pytest.mark.parametrize(
    "answer",
    [
        # PR 256 review example: the count describes contact details, not identifiers.
        "Under HIPAA Safe Harbor de-identification, 18 direct patient contact details must be redacted.",
        # The number and the word in different sentences are not bound.
        "Data is kept for 18 months. Identifiers are removed.",
        # More than 4 words between the count and "identifiers".
        "There are 18 rules covering how hospitals handle direct personal identifiers.",
    ],
)
def test_std02_count_not_bound_to_identifiers_fails(answer):
    from rag_dataset import keyword_present

    assert not keyword_present(_std02_count_keyword(), answer)


def test_std02_bot_example_now_fails_the_case(std02_result):
    answer = "Under HIPAA Safe Harbor de-identification, 18 direct patient contact details must be redacted."
    assert _keyword_failures(std02_result, answer) == ["required_keyword:18 identifiers"]


def test_proximity_keyword_rules():
    from rag_dataset import keyword_label, keyword_present

    assert keyword_label(("18 ~4 identifiers", "eighteen ~4 identifiers")) == "18 identifiers"
    assert keyword_label("18 ~4 identifier*") == "18 identifier"
    assert keyword_label("throttl*") == "throttl"
    assert not keyword_present("18 ~2 identifier*", "18 nonidentifiers")
    assert keyword_present("safe ~0 harbor", "Safe Harbor")
    with pytest.raises(ValueError):
        keyword_present("a ~1 b ~1 c", "a b c")
