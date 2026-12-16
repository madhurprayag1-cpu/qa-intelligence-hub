"""Groundedness must credit faithful paraphrase but still fail invented claims.

``groundedness`` is the claim-level (sentence) check; ``term_groundedness`` is the
older distinct-term overlap it replaced. Both share the term-matching rules tested
here, so the paraphrase and invention cases run against both metrics.
"""

from __future__ import annotations

import pytest

from evaluation import (
    _claim_words,
    _distinct_claim_words,
    _is_supported,
    _normalise,
    groundedness,
    term_groundedness,
    unsupported_terms,
)

BOTH_METRICS = pytest.mark.parametrize("metric", [groundedness, term_groundedness], ids=["claim", "term"])

FUP_CONTEXT = (
    "5G Fair Usage Policy (FUP): subscribers get 50GB of high-speed data per billing cycle. "
    "Once a subscriber exceeds 50GB, throttling reduces bandwidth to a maximum speed of 128 kbps "
    "and video streaming is capped at 480p."
)
NDC_CONTEXT = (
    "Airline ancillaries such as baggage and seat selection: the IATA NDC 21.3 schema defines ancillary offers."
)
HIPAA_CONTEXT = (
    "HIPAA Safe Harbor de-identification (45 CFR 164.514(b)(2)) requires that 18 explicit direct "
    "identifiers are redacted, masked, or removed before clinical data dissemination."
)
BAGGAGE_CONTEXT = (
    "Economy Class baggage allowance: one complimentary cabin baggage item up to 8kg. "
    "Standard checked baggage up to 23kg costs 35 EUR per bag. Additional pieces cost 45 EUR per piece."
)


@pytest.mark.parametrize(
    "answer, context",
    [
        # Inflections: "speeds"/"speed", "throttled"/"throttling", "defined"/"defines".
        (
            "Under the FUP, after you exceed 50GB your speeds are throttled to a maximum of 128 kbps "
            "and video streaming is capped at 480p.",
            FUP_CONTEXT,
        ),
        ("Airline ancillaries are defined under the IATA NDC 21.3 schema.", NDC_CONTEXT),
        # Function words and answer meta-language ("based on the provided context").
        (
            "Based on the provided context, HIPAA Safe Harbor requires that 18 direct identifiers "
            "be redacted, masked, or removed. The context does not list them individually.",
            HIPAA_CONTEXT,
        ),
        (
            # Negations/qualifiers ("No", "only") are claims now, so this paraphrase avoids them.
            "According to the context, you can bring one complimentary cabin item up to 8kg; "
            "additional pieces cost 45 EUR per piece.",
            BAGGAGE_CONTEXT,
        ),
    ],
)
@BOTH_METRICS
def test_faithful_paraphrase_scores_at_least_point_eight(metric, answer, context):
    result = metric(answer, context)
    assert result.score >= 0.8, (result.score, unsupported_terms(answer, context))
    assert result.passed is True


@pytest.mark.parametrize("hyphen", ["‐", "‑", "‒", "−"])
def test_unicode_hyphens_match_ascii_context(hyphen):
    answer = f"HIPAA Safe Harbor de{hyphen}identification requires 18 identifiers to be removed."
    result = groundedness(answer, HIPAA_CONTEXT)
    assert result.score == 1.0
    assert unsupported_terms(answer, HIPAA_CONTEXT) == []
    assert "de-identification" in _claim_words(answer)


def test_en_dash_range_is_a_separator_not_a_glued_token():
    assert _normalise("3–5 days") == "3 - 5 days"
    answer = "Refunds take 3–5 business days after inspection."
    context = "Refunds are issued within 3 to 5 business days after warehouse inspection."
    assert groundedness(answer, context).score >= 0.8


@pytest.mark.parametrize(
    "answer, context",
    [
        ("Passengers receive a free unicorn upgrade on Mars routes.", BAGGAGE_CONTEXT),
        ("Passengers receive a free unicorn upgrade on Mars routes.", FUP_CONTEXT),
        # Made-up entities and numbers on a topical answer.
        ("Platinum subscribers get 900GB at 10 Gbps with Starlink roaming in Antarctica.", FUP_CONTEXT),
        ("Business travellers receive 75 EUR lounge vouchers and helicopter transfers.", BAGGAGE_CONTEXT),
    ],
)
@BOTH_METRICS
def test_invented_answers_still_fail(metric, answer, context):
    result = metric(answer, context)
    assert result.score < 0.5, (result.score, unsupported_terms(answer, context))
    assert result.passed is False
    assert "Hallucination" in result.reason


def test_made_up_numbers_are_claims_matched_whole():
    assert _is_supported("35", _normalise(BAGGAGE_CONTEXT))
    assert not _is_supported("99", _normalise(BAGGAGE_CONTEXT))
    assert not _is_supported("99", "founded in 1999")
    assert "99" in unsupported_terms("Checked baggage costs 99 EUR per bag.", BAGGAGE_CONTEXT)


def test_stems_do_not_match_on_short_fragments():
    # "uses" -> "use" is below the minimum stem length, so it is not found in "user".
    assert not _is_supported("uses", "the user")
    assert _is_supported("speeds", "maximum speed")
    assert _is_supported("shared", "data is share-ready")  # "shared" -> "share"
    assert _is_supported("policies", "policy terms")  # "-ies" -> "-y"


def test_hyphenated_compound_supported_only_when_every_part_is():
    context = _normalise(HIPAA_CONTEXT)
    assert _is_supported("de-identified", context)
    assert not _is_supported("de-anonymised", context)


@pytest.mark.parametrize(
    "answer, context, invented",
    [
        (
            "Under the FUP your speeds are throttled; Mars unicorns get 999GB free.",
            FUP_CONTEXT,
            {"mars", "unicorns", "999gb"},
        ),
        ("Based on the context, ancillaries are defined by NDC 21.3 and blockchain.", NDC_CONTEXT, {"blockchain"}),
        (
            "De\u2011identification removes 18 identifiers and 7 secret biomarkers.",
            HIPAA_CONTEXT,
            {"secret", "biomarkers"},
        ),
    ],
)
def test_unsupported_terms_match_the_score_exactly(answer, context, invented):
    words = _distinct_claim_words(answer)
    missing = unsupported_terms(answer, context, limit=1000)
    assert invented <= set(missing)
    assert set(missing) <= set(words) and len(missing) == len(set(missing))
    expected = round((len(words) - len(missing)) / len(words), 4)
    assert term_groundedness(answer, context).score == expected


def test_meta_and_function_words_are_not_claims():
    words = _claim_words("Based on the provided context, you do get it; the document does specify.")
    assert words == []


# --- Fix 1: numbers with thousands separators or decimals are whole tokens. ---

KYC_CONTEXT = (
    "KYC onboarding tiers: Tier 1 (Basic) accounts have a $1,000 daily transfer limit. "
    "Tier 2 (Verified) allows $25,000 per day. Tier 3 (Enhanced) is for corporate accounts."
)


def test_numbers_with_separators_and_decimals_are_single_normalised_tokens():
    assert _claim_words("A $5,000 limit, $500,000 cap, NDC 21.3 and 3.5 GB.") == [
        "5000",
        "limit",
        "500000",
        "cap",
        "ndc",
        "21.3",
        "3.5",
    ]
    assert _claim_words("1,000,000 users") == ["1000000", "users"]


def test_made_up_thousands_figures_do_not_match_inside_other_numbers():
    context = _normalise(KYC_CONTEXT)
    assert _is_supported("1000", context)  # "$1,000" in the context
    assert _is_supported("25000", context)
    assert not _is_supported("5000", context)
    assert not _is_supported("000", context)  # no longer a fragment of "1,000"
    answer = "KYC Tier 1 accounts have a $5,000 daily limit and Tier 3 accounts have a $500,000 daily limit."
    assert {"5000", "500000"} <= set(unsupported_terms(answer, KYC_CONTEXT))
    assert groundedness(answer, KYC_CONTEXT, threshold=0.8).passed is False
    # The faithful figure still scores fully.
    assert groundedness("Tier 1 Basic accounts have a $1,000 daily transfer limit.", KYC_CONTEXT).score == 1.0


def test_decimal_numbers_match_whole():
    context = _normalise(NDC_CONTEXT)
    assert _is_supported("21.3", context)
    assert not _is_supported("21", context)  # "21" is not "21.3"
    assert not _is_supported("21.4", context)
    assert not _is_supported("3", "ndc 21.3")
    assert "99.9" in unsupported_terms("Ancillaries are defined in NDC schema 99.9.", NDC_CONTEXT)
    # A number after a non-numeric dot is still its own number ("pain.001").
    assert _is_supported("001", "iso 20022 pain.001 message")


# --- Fix 2: negations and restrictive qualifiers are claim terms. ---


@pytest.mark.parametrize(
    "word",
    [
        "not",
        "no",
        "never",
        "only",
        "may",
        "might",
        "optional",
        "without",
        "except",
        "none",
        "cannot",
        "nor",
        "neither",
        "all",
        "under",
        "over",
        "after",
        "before",
        "within",
        "more",
    ],
)
def test_negations_and_qualifiers_are_claim_terms(word):
    assert _claim_words(f"the {word} fee") == [word, "fee"]


PAIN_CONTEXT = (
    "ISO 20022 pain.001 Customer Credit Transfer Initiation messages require the debtor IBAN, "
    "creditor IBAN, receiving agent SWIFT BIC, instructed amount, currency and a 4-character "
    "ISO purpose code."
)


def test_qualifiers_match_whole_words_only():
    assert not _is_supported("not", "see the note on notifications")
    assert not _is_supported("all", "baggage allowance for small items")
    assert not _is_supported("under", "underwriting rules")
    assert not _is_supported("no", "now you know")
    assert _is_supported("not", "ssns must not be shown")
    assert _is_supported("only", "card-only payments")
    assert _is_supported("no", "no daily limit")


@pytest.mark.parametrize(
    "answer, context, claims",
    [
        (
            "Under ISO 20022, the pain.001 message only needs the creditor IBAN; "
            "the SWIFT BIC and purpose code are optional.",
            PAIN_CONTEXT,
            {"under", "only", "optional"},
        ),
        ("NDC 21.3 does not define ancillaries.", NDC_CONTEXT, {"not"}),
        ("Social Security Numbers may be sent without masking.", HIPAA_CONTEXT, {"may", "without"}),
        ("Tier 3 has no daily limit.", KYC_CONTEXT, {"no"}),
    ],
)
def test_contradicting_qualifiers_are_reported_unsupported(answer, context, claims):
    missing = unsupported_terms(answer, context, limit=1000)
    assert claims <= set(missing)
    assert groundedness(answer, context).score < 1.0


def test_contradiction_scores_below_the_faithful_answer():
    faithful = (
        "Under ISO 20022, the pain.001 message requires the debtor IBAN, creditor IBAN, SWIFT BIC and a purpose code."
    )
    contradiction = (
        "Under ISO 20022, the pain.001 message only needs the creditor IBAN; "
        "the SWIFT BIC and purpose code are optional."
    )
    assert groundedness(contradiction, PAIN_CONTEXT).score < groundedness(faithful, PAIN_CONTEXT).score


# --- Fix 3: repetition cannot inflate the score. ---


def test_score_is_over_distinct_claim_terms():
    stuffed = "ISO 20022 SWIFT: ISO 20022 SWIFT transfers are initiated by whispering the IBAN to a carrier pigeon."
    once = "ISO 20022 SWIFT transfers are initiated by whispering the IBAN to a carrier pigeon."
    assert _distinct_claim_words(stuffed) == _distinct_claim_words(once)
    assert groundedness(stuffed, PAIN_CONTEXT).score == groundedness(once, PAIN_CONTEXT).score
    assert groundedness(stuffed, PAIN_CONTEXT).passed is False


def test_repeating_supported_terms_does_not_hide_an_invented_one():
    base = "KYC tier limit is unlimited for crypto whales."
    stuffed = "KYC tier limit: the KYC tier limit KYC tier limit KYC tier limit is unlimited for crypto whales."
    assert groundedness(stuffed, KYC_CONTEXT).score == groundedness(base, KYC_CONTEXT).score
    assert groundedness(stuffed, KYC_CONTEXT, threshold=0.8).passed is False
    assert unsupported_terms(stuffed, KYC_CONTEXT) == ["unlimited", "crypto", "whales"]


@pytest.mark.parametrize("word", ["must", "shall", "should", "non"])
def test_obligation_words_and_non_prefix_are_claims(word):
    assert word in _claim_words(f"Customers {word} pay.") or word in _claim_words(f"{word}-compliant")


def test_mandatory_claim_against_permissive_context_is_unsupported():
    assert "must" in unsupported_terms("Customers must provide proof.", "Customers may provide proof.")


def test_non_prefix_is_not_found_inside_other_words():
    context = "Accounts are anonymous and compliant."
    assert not _is_supported("non-compliant", _normalise(context))


def test_words_and_stems_match_only_at_a_word_start():
    context = _normalise("The street address is processed.")
    assert not _is_supported("string", context)
    assert not _is_supported("proceed", context)
    assert _is_supported("process", context)
    assert _is_supported("address", context)
