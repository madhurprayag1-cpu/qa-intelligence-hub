"""Deterministic routing suggestions and content-bound decisions, not authority.

Vocabulary is a deliberately conservative, versioned subset of the five domain
packs and their regression maps. IDs and test references are advisory only:
nothing here grants repository paths, workflow execution, or deployment access.
A digest detects stale or changed content; it is NOT authentication or a signature.
The lexical policy does not understand intent, negation, quoted examples, or
context outside its curated phrases. A suggestion is never a decision.
"""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from dataclasses import asdict, dataclass
from typing import Literal

POLICY_VERSION = "domain-routing-v1"
SUPPORTED_DOMAINS = ("airline", "healthcare", "fintech", "ecommerce", "telecom")
_MAX_REQUIREMENT_LENGTH = 16_000

SuggestionStatus = Literal["suggested", "ambiguous", "unknown"]
DecisionType = Literal["confirmed", "override"]


@dataclass(frozen=True)
class _Signal:
    component_id: str
    terms: tuple[str, ...]
    test_ids: tuple[str, ...]


# Source: domains/<domain>/domain_pack.py, regression_map.py, and
# docs/domain-extension-guide.md. Shared/ambiguous words (e.g. payment, order,
# balance, privacy) do not vote alone. Each signal is one concept, regardless
# of how often its synonyms occur.
_AIR_SEARCH = ("tests/api/test_flight_search.py", "tests/ui/booking_3ds_e2e.spec.ts")
_AIR_BOOK = ("tests/api/test_bookings.py", "tests/ui/booking_3ds_e2e.spec.ts")
_AIR_PAYMENT = ("tests/api/test_payments.py", "tests/ui/booking_3ds_e2e.spec.ts")
_HEALTH = ("tests/domains/healthcare/test_healthcare_domain.py",)
_FINTECH = ("tests/domains/fintech/test_fintech_domain.py",)
_ECOM = ("tests/domains/ecommerce/test_ecommerce_domain.py",)
_TELECOM = ("tests/domains/telecom/test_telecom_domain.py",)
_CONTRACT = ("tests/contract/test_openapi_contract.py",)
_SECURITY = ("tests/security/test_security_suite.py",)

_SIGNALS: dict[str, tuple[_Signal, ...]] = {
    "airline": (
        _Signal("search", ("airline", "airlines", "aviation", "ndc"), _AIR_SEARCH),
        _Signal("search", ("flight", "flights", "air shopping"), _AIR_SEARCH),
        _Signal("search", ("airport", "airports", "airfare", "fare class"), _AIR_SEARCH),
        _Signal("bookings", ("airline booking", "flight booking", "passenger", "passengers", "pnr"), _AIR_BOOK),
        _Signal("bookings", ("seat inventory", "seat map", "seat reservation", "reserve a seat"), _AIR_BOOK),
        _Signal("payments", ("flight payment", "airline payment"), _AIR_PAYMENT),
    ),
    "healthcare": (
        _Signal("healthcare_core", ("healthcare", "health care", "clinical", "hospital"), _HEALTH),
        _Signal("healthcare_patients", ("patient", "patients", "mrn", "medical record"), _HEALTH),
        _Signal(
            "healthcare_fhir",
            ("fhir", "hl7", "loinc", "clinical observation", "vital signs"),
            _HEALTH + _CONTRACT,
        ),
        _Signal("healthcare_security", ("hipaa", "phi", "patient masking"), _HEALTH + _SECURITY),
        _Signal(
            "healthcare_scheduling",
            ("patient appointment", "clinical appointment", "medical appointment", "practitioner"),
            _HEALTH,
        ),
        _Signal("healthcare_dosage", ("dosage", "pediatric", "pharmacology"), _HEALTH),
    ),
    "fintech": (
        _Signal("fintech_core", ("fintech", "banking", "digital bank"), _FINTECH),
        _Signal("fintech_ledger", ("ledger", "double entry", "bank transfer", "account balance"), _FINTECH),
        _Signal("fintech_iso20022", ("swift payment", "iso 20022", "iso20022", "iban"), _FINTECH + _CONTRACT),
        _Signal("fintech_kyc", ("kyc", "aml", "sanctions screening"), _FINTECH),
        _Signal("fintech_fraud", ("transaction fraud", "fraud detection", "transaction velocity"), _FINTECH),
        _Signal("fintech_exchange", ("foreign exchange", "fx rate", "currency conversion"), _FINTECH),
    ),
    "ecommerce": (
        _Signal("ecommerce_catalog", ("ecommerce", "e commerce", "digital retail", "product catalog"), _ECOM),
        _Signal("ecommerce_catalog", ("sku", "skus", "product listing"), _ECOM),
        _Signal("ecommerce_cart_pricing", ("cart", "shopping cart", "promo code", "coupon"), _ECOM),
        _Signal(
            "ecommerce_checkout_inventory",
            ("cart checkout", "retail checkout", "flash sale", "oversell", "stock quantity"),
            _ECOM,
        ),
        _Signal("ecommerce_order_lifecycle", ("order fulfillment", "order lifecycle", "shipment tracking"), _ECOM),
        _Signal("ecommerce_returns_refunds", ("product return", "return merchandise", "rma", "restock"), _ECOM),
    ),
    "telecom": (
        _Signal("telecom_core", ("telecom", "telecommunications", "5g", "volte"), _TELECOM),
        _Signal("telecom_subscribers", ("subscriber provisioning", "msisdn", "imsi", "iccid"), _TELECOM),
        _Signal("telecom_subscribers", ("sim", "esim", "sim swap"), _TELECOM),
        _Signal("telecom_rating_billing", ("cdr", "tariff plan", "data throttling", "fup", "usage rating"), _TELECOM),
        _Signal("telecom_roaming", ("roaming", "vplmn"), _TELECOM),
        _Signal("telecom_cpni_privacy", ("cpni", "masked msisdn"), _TELECOM + _SECURITY),
    ),
}


@dataclass(frozen=True)
class DomainCandidate:
    domain_id: str
    score: int
    evidence: tuple[str, ...]
    component_ids: tuple[str, ...]
    test_ids: tuple[str, ...]


@dataclass(frozen=True)
class DomainSuggestion:
    policy_version: str
    requirement_digest: str
    status: SuggestionStatus
    primary_domain: str | None
    secondary_domains: tuple[str, ...]
    candidates: tuple[DomainCandidate, ...]
    digest: str


@dataclass(frozen=True)
class RoutingDecision:
    policy_version: str
    requirement_digest: str
    primary_domain: str
    secondary_domains: tuple[str, ...]
    decision_type: DecisionType
    suggestion_digest: str
    digest: str
    component_ids: tuple[str, ...]
    test_ids: tuple[str, ...]


def normalize_requirement(requirement: str) -> str:
    """Canonicalize Unicode/line endings and trim outer whitespace, preserving content."""
    if not isinstance(requirement, str) or len(requirement) > _MAX_REQUIREMENT_LENGTH:
        raise ValueError("Invalid requirement text")
    normalized = unicodedata.normalize("NFC", requirement.replace("\r\n", "\n").replace("\r", "\n")).strip()
    if not normalized or len(normalized) > _MAX_REQUIREMENT_LENGTH:
        raise ValueError("Invalid requirement text")
    try:
        normalized.encode("utf-8")
    except UnicodeError as exc:
        raise ValueError("Invalid requirement text") from exc
    return normalized


def _digest(data: object) -> str:
    canonical = json.dumps(data, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _tokens(text: str) -> str:
    return " " + " ".join(re.findall(r"[^\W_]+", text.casefold())) + " "


def _matched_candidates(normalized: str) -> tuple[DomainCandidate, ...]:
    text = _tokens(normalized)
    candidates: list[DomainCandidate] = []
    for domain in SUPPORTED_DOMAINS:
        evidence: set[str] = set()
        components: set[str] = set()
        tests: set[str] = set()
        score = 0
        for signal in _SIGNALS[domain]:
            matches = {term for term in signal.terms if _tokens(term) in text}
            if matches:
                score += 1
                evidence.update(matches)
                components.add(signal.component_id)
                tests.update(signal.test_ids)
        if score:
            candidates.append(
                DomainCandidate(domain, score, tuple(sorted(evidence)), tuple(sorted(components)), tuple(sorted(tests)))
            )
    return tuple(sorted(candidates, key=lambda candidate: (-candidate.score, candidate.domain_id)))


def suggest_domains(requirement: str) -> DomainSuggestion:
    """Return evidence-backed possible routing; never lock or execute a decision."""
    normalized = normalize_requirement(requirement)
    requirement_digest = hashlib.sha256(normalized.encode("utf-8")).hexdigest()
    candidates = _matched_candidates(normalized)
    status: SuggestionStatus
    primary: str | None = None
    secondary: tuple[str, ...] = ()
    if not candidates:
        status = "unknown"
    elif len(candidates) > 1 and candidates[0].score - candidates[1].score < 2:
        # Equal or narrowly separated evidence: let the client choose explicitly.
        status = "ambiguous"
    else:
        status = "suggested"
        primary = candidates[0].domain_id
        secondary = tuple(sorted(candidate.domain_id for candidate in candidates[1:]))
    digest = _digest(
        {
            "policy_version": POLICY_VERSION,
            "requirement_digest": requirement_digest,
            "status": status,
            "primary_domain": primary,
            "secondary_domains": secondary,
            "candidates": [asdict(candidate) for candidate in candidates],
        }
    )
    return DomainSuggestion(POLICY_VERSION, requirement_digest, status, primary, secondary, candidates, digest)


def _selection(primary_domain: str, secondary_domains: tuple[str, ...]) -> tuple[str, ...]:
    if (
        not isinstance(primary_domain, str)
        or primary_domain not in SUPPORTED_DOMAINS
        or not isinstance(secondary_domains, (tuple, list))
        or len(secondary_domains) >= len(SUPPORTED_DOMAINS)
        or any(not isinstance(domain, str) or domain not in SUPPORTED_DOMAINS for domain in secondary_domains)
        or primary_domain in secondary_domains
        or len(set(secondary_domains)) != len(secondary_domains)
    ):
        raise ValueError("Invalid selected domains")
    return tuple(sorted(secondary_domains))


def _hints(suggestion: DomainSuggestion, selected: tuple[str, ...]) -> tuple[tuple[str, ...], tuple[str, ...]]:
    candidates = {candidate.domain_id: candidate for candidate in suggestion.candidates}
    components: set[str] = set()
    tests: set[str] = set()
    for domain in selected:
        candidate = candidates.get(domain)
        if candidate:
            components.update(candidate.component_ids)
            tests.update(candidate.test_ids)
        else:
            # An explicit override can select an unmatched domain: suggest its
            # existing trusted baseline components/tests without inventing evidence.
            for signal in _SIGNALS[domain]:
                components.add(signal.component_id)
                tests.update(signal.test_ids)
    return tuple(sorted(components)), tuple(sorted(tests))


def lock_routing(
    requirement: str,
    suggestion_digest: str,
    *,
    primary_domain: str,
    secondary_domains: tuple[str, ...] = (),
    override: bool = False,
) -> RoutingDecision:
    """Bind an explicit confirmation/override to the current policy and requirement.

    Callers must separately authenticate/authorize the client and keep the locked
    representation. The function does not authorize or perform any side effect.
    """
    secondary = _selection(primary_domain, secondary_domains)
    if type(override) is not bool:
        raise ValueError("Expected explicit boolean override")
    suggestion = suggest_domains(requirement)
    if suggestion_digest != suggestion.digest:
        raise ValueError("Stale or invalid domain suggestion")
    if not override and (
        suggestion.status != "suggested"
        or primary_domain != suggestion.primary_domain
        or secondary != suggestion.secondary_domains
    ):
        raise ValueError("Explicit override required for unresolved or changed routing")
    decision_type: DecisionType = "override" if override else "confirmed"
    components, tests = _hints(suggestion, (primary_domain, *secondary))
    digest = _digest(
        {
            "policy_version": POLICY_VERSION,
            "requirement_digest": suggestion.requirement_digest,
            "primary_domain": primary_domain,
            "secondary_domains": secondary,
            "decision_type": decision_type,
            "suggestion_digest": suggestion.digest,
            "component_ids": components,
            "test_ids": tests,
        }
    )
    return RoutingDecision(
        POLICY_VERSION,
        suggestion.requirement_digest,
        primary_domain,
        secondary,
        decision_type,
        suggestion.digest,
        digest,
        components,
        tests,
    )


def verify_routing(requirement: str, decision: RoutingDecision) -> bool:
    """Recompute the current routing policy, rejecting stale or modified decisions.

    This is structural/content verification only, not proof who confirmed it.
    """
    if not isinstance(decision, RoutingDecision) or decision.decision_type not in ("confirmed", "override"):
        return False
    try:
        expected = lock_routing(
            requirement,
            decision.suggestion_digest,
            primary_domain=decision.primary_domain,
            secondary_domains=decision.secondary_domains,
            override=decision.decision_type == "override",
        )
    except ValueError:
        return False
    return expected == decision
