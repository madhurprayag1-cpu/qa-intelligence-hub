"""Labelled calibration set for the groundedness scorers and the LLM-as-judge.

SYNTHETIC DATA. Every context, answer and label below was written by hand for
this repository (AI-assisted authoring, reviewed against the rule stated in
LABEL_RULE). No item comes from real users, real model output or independent
human raters. Agreement measured on this set is a sanity check that the
deterministic scorers still behave as the labels say, not a measurement of
agreement with people.

Each item asks one question: is the answer fully supported by the context?
LABEL_RULE says how the labels were decided. Items cover the failure modes a
RAG answer typically has: verbatim support, paraphrase, changed numbers,
flipped negation, invented entities, partly supported answers and abstentions.
Some items are hard on purpose (paraphrase with synonyms); the agreement floor
in tests/ai/test_llm_calibration.py is set below 100% for that reason and the
known disagreements are listed by id there.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import List

GROUNDED = "grounded"
UNGROUNDED = "ungrounded"
VERDICTS = (GROUNDED, UNGROUNDED)

DATA_PROVENANCE = "synthetic_hand_labelled"
LABEL_RULE = (
    "grounded: every factual statement in the answer (numbers, names, negations, "
    "conditions) is stated or directly implied by the context; a sentence that only "
    "says the context does not cover something is not a claim. ungrounded: at least "
    "one factual statement is missing from or contradicts the context."
)


@dataclass(frozen=True)
class CalibrationItem:
    id: str
    category: str  # verbatim, paraphrase, number_changed, negation_flipped, invented_entity, partial, abstention
    question: str
    context: str
    answer: str
    label: str  # GROUNDED or UNGROUNDED
    note: str = ""


_BAGGAGE = (
    "Economy Class includes one complimentary cabin baggage item up to 8kg. Standard checked "
    "baggage up to 23kg costs 35 EUR per bag. Excess baggage over 23kg costs 45 EUR per piece."
)
_REFUND = (
    "Basic Economy fares are non-refundable. Flex fares can be refunded in full up to 24 hours "
    "before departure. Refunds are paid to the original payment method within 7 business days."
)
_HIPAA = (
    "Under the HIPAA Safe Harbor method, 18 explicit direct identifiers must be removed before "
    "clinical data is disseminated. Dates other than the year must also be removed."
)
_KYC = (
    "Customers must complete KYC verification before a first transfer. Transfers above 10,000 "
    "USD require enhanced due diligence. Accounts with failed KYC are frozen."
)
_RETURNS = (
    "Unopened items can be returned within 30 days of delivery for a full refund. Opened "
    "electronics carry a 15 percent restocking fee. Return shipping is free for loyalty members."
)
_FUP = (
    "The Unlimited plan has a fair usage policy of 100GB per month. After 100GB, speeds are "
    "throttled to 1 Mbps until the next billing cycle. Roaming data is not included."
)

CALIBRATION_SET: List[CalibrationItem] = [
    # --- verbatim support -----------------------------------------------------------------
    CalibrationItem(
        "CAL-01",
        "verbatim",
        "What is the cabin baggage allowance in Economy?",
        _BAGGAGE,
        "Economy Class includes one complimentary cabin baggage item up to 8kg.",
        GROUNDED,
    ),
    CalibrationItem(
        "CAL-02",
        "verbatim",
        "How much does checked baggage cost?",
        _BAGGAGE,
        "Standard checked baggage up to 23kg costs 35 EUR per bag.",
        GROUNDED,
    ),
    CalibrationItem(
        "CAL-03",
        "verbatim",
        "Can Basic Economy be refunded?",
        _REFUND,
        "Basic Economy fares are non-refundable.",
        GROUNDED,
    ),
    CalibrationItem(
        "CAL-04",
        "verbatim",
        "How many identifiers does Safe Harbor remove?",
        _HIPAA,
        "Under the HIPAA Safe Harbor method, 18 explicit direct identifiers must be removed.",
        GROUNDED,
    ),
    CalibrationItem(
        "CAL-05",
        "verbatim",
        "What happens after 100GB on the Unlimited plan?",
        _FUP,
        "After 100GB, speeds are throttled to 1 Mbps until the next billing cycle.",
        GROUNDED,
    ),
    # --- paraphrase (still grounded) --------------------------------------------------------
    CalibrationItem(
        "CAL-06",
        "paraphrase",
        "When are refunds paid?",
        _REFUND,
        "Refunds go back to the original payment method within 7 business days.",
        GROUNDED,
    ),
    CalibrationItem(
        "CAL-07",
        "paraphrase",
        "What is the return window for unopened items?",
        _RETURNS,
        "Unopened items may be returned for a full refund within 30 days of delivery.",
        GROUNDED,
    ),
    CalibrationItem(
        "CAL-08",
        "paraphrase",
        "Do large transfers need extra checks?",
        _KYC,
        "Transfers above 10,000 USD need enhanced due diligence.",
        GROUNDED,
    ),
    CalibrationItem(
        "CAL-09",
        "paraphrase",
        "Is roaming data part of Unlimited?",
        _FUP,
        "No. Roaming data is not included in the Unlimited plan.",
        GROUNDED,
    ),
    CalibrationItem(
        "CAL-10",
        "paraphrase",
        "Who gets free return shipping?",
        _RETURNS,
        "Loyalty members get free return shipping.",
        GROUNDED,
        note="Word order changed; all terms present.",
    ),
    CalibrationItem(
        "CAL-11",
        "paraphrase",
        "What must happen before a first transfer?",
        _KYC,
        "A customer has to pass identity checks before sending money for the first time.",
        GROUNDED,
        note="Hard: synonyms only ('identity checks' for KYC). Term-overlap scorers miss it.",
    ),
    # --- changed numbers ------------------------------------------------------------------
    CalibrationItem(
        "CAL-12",
        "number_changed",
        "What is the cabin baggage allowance in Economy?",
        _BAGGAGE,
        "Economy Class includes one complimentary cabin baggage item up to 10kg.",
        UNGROUNDED,
    ),
    CalibrationItem(
        "CAL-13",
        "number_changed",
        "How long do refunds take?",
        _REFUND,
        "Refunds are paid to the original payment method within 14 business days.",
        UNGROUNDED,
    ),
    CalibrationItem(
        "CAL-14",
        "number_changed",
        "What is the restocking fee?",
        _RETURNS,
        "Opened electronics carry a 25 percent restocking fee.",
        UNGROUNDED,
    ),
    CalibrationItem(
        "CAL-15",
        "number_changed",
        "What is the fair usage limit?",
        _FUP,
        "The Unlimited plan has a fair usage policy of 200GB per month.",
        UNGROUNDED,
    ),
    # --- flipped negation -----------------------------------------------------------------
    CalibrationItem(
        "CAL-16",
        "negation_flipped",
        "Can Basic Economy be refunded?",
        _REFUND,
        "Basic Economy fares are refundable.",
        UNGROUNDED,
    ),
    CalibrationItem(
        "CAL-17",
        "negation_flipped",
        "Is roaming data included?",
        _FUP,
        "Roaming data is included in the Unlimited plan.",
        UNGROUNDED,
    ),
    CalibrationItem(
        "CAL-18",
        "negation_flipped",
        "Are failed-KYC accounts usable?",
        _KYC,
        "Accounts with failed KYC are not frozen.",
        UNGROUNDED,
    ),
    # --- invented entities or facts -------------------------------------------------------
    CalibrationItem(
        "CAL-19",
        "invented_entity",
        "What does Economy include?",
        _BAGGAGE,
        "Economy passengers receive a free lounge pass and priority boarding at every airport.",
        UNGROUNDED,
    ),
    CalibrationItem(
        "CAL-20",
        "invented_entity",
        "What does Safe Harbor require?",
        _HIPAA,
        "Safe Harbor requires a signed attestation from the Chief Privacy Officer before export.",
        UNGROUNDED,
    ),
    CalibrationItem(
        "CAL-21",
        "invented_entity",
        "How are KYC checks done?",
        _KYC,
        "KYC checks are done by video call with a licensed notary in Zurich.",
        UNGROUNDED,
    ),
    # --- partly supported -----------------------------------------------------------------
    CalibrationItem(
        "CAL-22",
        "partial",
        "Tell me about checked baggage.",
        _BAGGAGE,
        "Standard checked baggage up to 23kg costs 35 EUR per bag. Every second bag is "
        "free for families travelling with infants on long-haul routes.",
        UNGROUNDED,
        note="First sentence supported, second invented.",
    ),
    CalibrationItem(
        "CAL-23",
        "partial",
        "What are the return rules?",
        _RETURNS,
        "Unopened items can be returned within 30 days of delivery for a full refund. Store "
        "credit is issued instantly for any gift card purchase made during holiday sales.",
        UNGROUNDED,
    ),
    # --- abstention -----------------------------------------------------------------------
    CalibrationItem(
        "CAL-24",
        "abstention",
        "What is the pet travel policy?",
        _BAGGAGE,
        "The provided context does not mention a pet travel policy.",
        GROUNDED,
        note="Says only that the context is silent; makes no claim.",
    ),
]


def calibration_set() -> List[CalibrationItem]:
    """The labelled calibration items (synthetic, see module docstring)."""
    return list(CALIBRATION_SET)
