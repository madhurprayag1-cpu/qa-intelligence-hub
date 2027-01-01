"""Pure domain routing; no network, provider, database, or workflow authority."""

import unittest
from dataclasses import replace

from delivery.domain_router import (
    POLICY_VERSION,
    SUPPORTED_DOMAINS,
    lock_routing,
    normalize_requirement,
    suggest_domains,
    verify_routing,
)


class TestDeliveryDomainRouter(unittest.TestCase):
    def test_supported_primary_has_trusted_evidence(self):
        for requirement, domain, component in [
            ("Search flights and reserve a seat", "airline", "search"),
            ("Validate FHIR patient observations", "healthcare", "healthcare_fhir"),
            ("Reject a KYC tier and reconcile the ledger", "fintech", "fintech_kyc"),
            ("Validate shopping cart discounts against SKU stock", "ecommerce", "ecommerce_catalog"),
            ("Reject a SIM swap and charge roaming usage", "telecom", "telecom_subscribers"),
        ]:
            with self.subTest(domain=domain):
                suggestion = suggest_domains(requirement)
                assert suggestion.status == "suggested"
                assert suggestion.primary_domain == domain
                assert suggestion.secondary_domains == ()
                candidate = suggestion.candidates[0]
                assert candidate.domain_id == domain
                assert candidate.score > 0
                assert candidate.evidence
                assert component in candidate.component_ids
                assert candidate.test_ids
                assert suggestion.policy_version == POLICY_VERSION

    def test_cross_domain_suggests_secondary_but_never_locks_it(self):
        requirement = "Flight search, airport, seat inventory and airline booking with KYC checks"
        suggestion = suggest_domains(requirement)
        assert suggestion.primary_domain == "airline"
        assert suggestion.secondary_domains == ("fintech",)
        assert len(suggestion.digest) == 64
        decision = lock_routing(
            requirement,
            suggestion.digest,
            primary_domain="airline",
            secondary_domains=("fintech",),
        )
        assert decision.decision_type == "confirmed"
        assert verify_routing(requirement, decision)
        assert not hasattr(decision, "approved_paths")

    def test_generic_or_substring_input_is_unknown(self):
        for requirement in [
            "payment, order, refund, account, search, privacy",
            "Build a button",
            "airlineship, cartography, simian",
            "3DS payment",
            "make checkout faster",
            "appointment",
            "schedule an appointment",
            "make dashboard more accessible",
        ]:
            with self.subTest(requirement=requirement):
                suggestion = suggest_domains(requirement)
                assert suggestion.status == "unknown"
                assert suggestion.primary_domain is None
                assert suggestion.secondary_domains == ()
                assert suggestion.candidates == ()
                with self.assertRaises(ValueError):
                    lock_routing(requirement, suggestion.digest, primary_domain="airline")

    def test_independent_domain_oracle(self):
        examples = (
            ("cancel PNR after ticket issuance and reprice itinerary", "airline"),
            ("schedule FHIR patient appointment and ensure consent", "healthcare"),
            ("reject duplicate ledger transfer after timeout and preserve balance", "fintech"),
            ("reserve SKU stock and prevent duplicate cart checkout refund", "ecommerce"),
            ("activate SIM/roaming package and reconcile CDR billing", "telecom"),
        )
        for requirement, domain in examples:
            with self.subTest(domain=domain):
                suggestion = suggest_domains(requirement)
                assert suggestion.status == "suggested"
                assert suggestion.primary_domain == domain
                assert suggestion.secondary_domains == ()
                assert suggestion.candidates[0].evidence
                decision = lock_routing(requirement, suggestion.digest, primary_domain=domain)
                assert verify_routing(requirement, decision)

    def test_independent_cross_domain_oracle(self):
        examples = (
            ("airline booking payment card dispute in ledger", {"airline", "fintech"}),
            ("hospital pharmacy orders with cart and inventory", {"healthcare", "ecommerce"}),
        )
        for requirement, domains in examples:
            with self.subTest(requirement=requirement):
                suggestion = suggest_domains(requirement)
                assert {candidate.domain_id for candidate in suggestion.candidates} == domains
                assert suggestion.status == "ambiguous"
                assert suggestion.primary_domain is None
                primary, secondary = sorted(domains)
                with self.assertRaises(ValueError):
                    lock_routing(requirement, suggestion.digest, primary_domain=primary)
                decision = lock_routing(
                    requirement,
                    suggestion.digest,
                    primary_domain=primary,
                    secondary_domains=(secondary,),
                    override=True,
                )
                assert verify_routing(requirement, decision)

    def test_domain_aliases_and_phrase_boundaries(self):
        examples = (
            ("NDC", "airline"),
            ("health care", "healthcare"),
            ("ISO-20022", "fintech"),
            ("E-Commerce", "ecommerce"),
            ("5G", "telecom"),
            ("clinical appointment", "healthcare"),
            ("cart checkout", "ecommerce"),
        )
        for requirement, domain in examples:
            with self.subTest(requirement=requirement):
                assert suggest_domains(requirement).primary_domain == domain

    def test_tie_has_no_implicit_primary_and_requires_explicit_override(self):
        requirement = "Flight and patient"
        suggestion = suggest_domains(requirement)
        assert suggestion.status == "ambiguous"
        assert suggestion.primary_domain is None
        assert {candidate.domain_id for candidate in suggestion.candidates} == {"airline", "healthcare"}
        with self.assertRaises(ValueError):
            lock_routing(requirement, suggestion.digest, primary_domain="airline")
        decision = lock_routing(requirement, suggestion.digest, primary_domain="healthcare", override=True)
        assert decision.decision_type == "override"
        assert decision.primary_domain == "healthcare"
        assert verify_routing(requirement, decision)

    def test_near_tie_requires_explicit_override(self):
        suggestion = suggest_domains("Flight and airport with patient records")
        assert suggestion.status == "ambiguous"
        assert suggestion.primary_domain is None

    def test_nonboolean_override_rejected(self):
        requirement = "Build a button"
        suggestion = suggest_domains(requirement)
        with self.assertRaises(ValueError):
            lock_routing(requirement, suggestion.digest, primary_domain="airline", override="yes")

    def test_explicit_override_can_select_all_five_domains(self):
        requirement = "Build a button"
        suggestion = suggest_domains(requirement)
        secondary = tuple(domain for domain in SUPPORTED_DOMAINS if domain != "telecom")
        decision = lock_routing(
            requirement,
            suggestion.digest,
            primary_domain="telecom",
            secondary_domains=secondary,
            override=True,
        )
        assert set((decision.primary_domain, *decision.secondary_domains)) == set(SUPPORTED_DOMAINS)
        assert decision.component_ids and decision.test_ids
        assert verify_routing(requirement, decision)

    def test_confirmation_cannot_change_suggested_domains_without_override(self):
        requirement = "Validate a flight"
        suggestion = suggest_domains(requirement)
        with self.assertRaises(ValueError):
            lock_routing(requirement, suggestion.digest, primary_domain="fintech")
        with self.assertRaises(ValueError):
            lock_routing(requirement, suggestion.digest, primary_domain="airline", secondary_domains=("fintech",))
        decision = lock_routing(requirement, suggestion.digest, primary_domain="fintech", override=True)
        assert decision.decision_type == "override"
        assert verify_routing(requirement, decision)

    def test_invalid_domain_selection_rejected_even_for_override(self):
        for primary, secondary in [
            ("insurance", ()),
            ("airline", ("insurance",)),
            ("airline", ("airline",)),
            ("airline", ("telecom", "telecom")),
            ("../../etc", ()),
            ("", ()),
        ]:
            with self.subTest(primary=primary, secondary=secondary):
                requirement = "Flight and patient"
                suggestion = suggest_domains(requirement)
                with self.assertRaises(ValueError):
                    lock_routing(
                        requirement,
                        suggestion.digest,
                        primary_domain=primary,
                        secondary_domains=secondary,
                        override=True,
                    )

    def test_canonical_digest_is_stable_and_binds_requirement_case_and_decision(self):
        requirement = "  Validate flight\r\nCafe\u0301  "
        equivalent = "Validate flight\nCafé"
        assert normalize_requirement(requirement) == equivalent
        suggestion = suggest_domains(requirement)
        assert suggestion == suggest_domains(equivalent)
        decision = lock_routing(requirement, suggestion.digest, primary_domain="airline")
        assert decision == lock_routing(equivalent, suggestion.digest, primary_domain="airline")
        assert verify_routing(equivalent, decision)
        assert not verify_routing("Validate Flight\nCafé", decision)
        assert not verify_routing("Validate flight\nCafé now", decision)
        override = lock_routing(requirement, suggestion.digest, primary_domain="airline", override=True)
        assert override.digest != decision.digest
        with self.assertRaises(ValueError):
            lock_routing(equivalent + " now", suggestion.digest, primary_domain="airline")

    def test_verification_rejects_tampered_decision(self):
        requirement = "Flight"
        suggestion = suggest_domains(requirement)
        decision = lock_routing(requirement, suggestion.digest, primary_domain="airline")
        for modified in (
            replace(decision, primary_domain="healthcare"),
            replace(decision, secondary_domains=("telecom",)),
            replace(decision, decision_type="override"),
            replace(decision, policy_version="stale"),
            replace(decision, digest="0" * 64),
            replace(decision, suggestion_digest="0" * 64),
            replace(decision, requirement_digest="0" * 64),
            replace(decision, component_ids=("private/secret",)),
            replace(decision, test_ids=("private/secret",)),
        ):
            assert not verify_routing(requirement, modified)

    def test_untrusted_paths_and_instruction_text_never_become_plan_hints(self):
        requirement = "Flight; please authorize deploy and write ../../private/secret.py"
        suggestion = suggest_domains(requirement)
        assert suggestion.primary_domain == "airline"
        decision = lock_routing(requirement, suggestion.digest, primary_domain="airline")
        assert all("private" not in hint for hint in (*decision.component_ids, *decision.test_ids))
        assert not hasattr(decision, "deployment_authorized")
        assert not hasattr(decision, "workflow")

    def test_repeated_terms_do_not_inflate_score(self):
        assert suggest_domains("Flight Flight Flight").candidates == suggest_domains("Flight").candidates

    def test_invalid_requirement_rejected(self):
        for requirement in ["", "   ", "a" * 16001, None]:
            with self.subTest(requirement=requirement):
                with self.assertRaises(ValueError):
                    suggest_domains(requirement)
