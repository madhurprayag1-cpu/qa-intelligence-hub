"""Unified End-to-End Portfolio Demonstration Runner.

See docs/ENGINEERING_PRINCIPLES.md Sections 1-6, 8-10, 18, 24, 35, 36 and 40.
- Runs seven checks in memory on synthetic data. It touches no deployment and no production data.
- Module 1: Multi-Domain Registry & Per-Request Domain Selection (Airline, Healthcare, FinTech, E-Commerce, Telecom).
- Module 2: Synthetic Data Generation across 5 Domain Packs.
- Module 3: Intentional Defect Engineering Catalogs (29 documented defects).
- Module 4: Dual-Plane RAG & Groundedness Non-Fabrication Guardrail.
- Module 5: Rule-based QA assistants (RCA, locator suggestion, release summary); no model is called.
- Module 6: Regression Selector (changed files to test files, fixed rules).
- Module 7: Multi-Signal Release Quality Gate Governance (PRODUCTION_STRICT).
"""

import argparse
import asyncio
import inspect
import json
import logging
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict, List, Tuple, Union

_REPO_ROOT = Path(__file__).resolve().parent.parent
for _d in ["", "backend", "ai-engine", "qa-engine"]:
    _p = str(_REPO_ROOT / _d) if _d else str(_REPO_ROOT)
    if _p not in sys.path:
        sys.path.insert(0, _p)

if sys.stdout and hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except (OSError, ValueError):  # io.UnsupportedOperation, or a closed/detached stream
        pass

from app.core.ai_provider import MockAIProvider, MockEmbeddingProvider
from agents import DefectRCAAgent, ReportingAgent, UIHealingAgent
from domain_registry import UnsupportedDomainError, domain_registry
from evaluation import groundedness
from quality_gate import PRESET_POLICIES, QualityGateInput, evaluate_policy_gate
from rag import RAGPipeline
from regression_selector import select_regression_tests

logger = logging.getLogger(__name__)


@dataclass
class DemoModuleResult:
    module_id: str
    title: str
    status: str  # "PASSED", "FAILED"
    elapsed_ms: float
    summary: str
    details: Dict[str, Any] = field(default_factory=dict)


@dataclass
class PortfolioDemoReport:
    total_modules: int
    passed_modules: int
    failed_modules: int
    total_duration_ms: float
    modules: List[DemoModuleResult]
    overall_status: str  # "PASSED", "FAILED"


def _elapsed_ms(start: float) -> float:
    """Milliseconds since ``start`` (a time.perf_counter() value), rounded to 2 places."""
    return round((time.perf_counter() - start) * 1000, 2)


# A module check runs one demo module: it raises on any failed assertion and
# otherwise returns the (summary, details) shown for a PASSED module.
ModuleOutcome = Tuple[str, Dict[str, Any]]
ModuleCheck = Callable[[], Union[ModuleOutcome, Awaitable[ModuleOutcome]]]


async def _run_module(module_id: str, title: str, check: ModuleCheck) -> DemoModuleResult:
    """Time one module check; any exception becomes a FAILED result with its message."""
    start = time.perf_counter()
    try:
        outcome = check()
        if inspect.isawaitable(outcome):
            outcome = await outcome
        summary, details = outcome
        return DemoModuleResult(
            module_id=module_id,
            title=title,
            status="PASSED",
            elapsed_ms=_elapsed_ms(start),
            summary=summary,
            details=details,
        )
    except Exception as exc:
        logger.debug("Demo module %s failed", module_id, exc_info=True)
        return DemoModuleResult(
            module_id=module_id,
            title=title,
            status="FAILED",
            elapsed_ms=_elapsed_ms(start),
            summary=f"Failed: {exc}",
        )


# -----------------------------------------------------------------------
# Module 1: Multi-Domain Registry & Per-Request Domain Selection
# -----------------------------------------------------------------------
def _check_domain_registry() -> ModuleOutcome:
    # Verify that all 5 domain packs are registered
    domains = domain_registry.list_domain_ids()
    assert "airline" in domains, "Airline domain pack missing"
    assert "healthcare" in domains, "Healthcare domain pack missing"
    assert "fintech" in domains, "FinTech domain pack missing"
    assert "ecommerce" in domains, "E-Commerce domain pack missing"
    assert "telecom" in domains, "Telecom domain pack missing"

    # Verify per-request domain resolution: each pack is looked up by id,
    # with no process-wide switch (roadmap P3-7 removed it).
    default_before = domain_registry.get_active_domain_id()
    for domain_id in ("healthcare", "fintech", "ecommerce", "telecom"):
        assert domain_registry.validate_domain(domain_id) == domain_id
        pack = domain_registry.get(domain_id)
        assert pack is not None and pack.domain_id == domain_id
    assert domain_registry.get_active_domain_id() == default_before, "Domain lookup changed the default domain"

    # Verify strict validation & error handling
    rejected = False
    try:
        domain_registry.validate_domain("unknown_sector")
    except UnsupportedDomainError:
        rejected = True
    assert rejected, "Invalid domain failed to trigger UnsupportedDomainError"

    return (
        "All 5 domain packs are registered and can be selected per request, with no process-wide switch.",
        {
            "registered_domains": domains,
            "default_domain": domain_registry._default_domain,
            "strict_validation_enforced": True,
        },
    )


# -----------------------------------------------------------------------
# Module 2: Synthetic Data Generation across Domains
# -----------------------------------------------------------------------
def _check_data_factories() -> ModuleOutcome:
    # 1. Airline synthetic passenger
    from domains.airline.factories import PassengerFactory

    passenger = PassengerFactory.build(index=0)
    assert passenger.name != "", "Airline passenger name empty"

    # 2. Healthcare synthetic patient & dosage calculation
    from domains.healthcare.factories import ClinicalDosageCalculator, PatientFactory

    patient = PatientFactory.build(index=0)
    assert patient.mrn.startswith("MRN-"), "Healthcare MRN format invalid"
    dosage = ClinicalDosageCalculator.calculate(weight_kg=15.0, mg_per_kg=20.0)
    assert dosage["single_dose_mg"] == 300.0, "Dosage calculation error"

    # 3. FinTech synthetic bank account & FX precision
    from domains.fintech.factories import AccountFactory, FXCalculator
    from domains.fintech.models import Currency

    account = AccountFactory.build(index=0)
    assert account.account_id.startswith("ACC-"), "FinTech account format invalid"
    fx = FXCalculator.convert(amount=100.0, from_curr=Currency.USD, to_curr=Currency.EUR)
    assert fx["converted_amount"] > 0.0, "FX conversion failed"

    # 4. E-Commerce synthetic product & cart pricing
    from domains.ecommerce.factories import CartFactory, ProductFactory
    from domains.ecommerce.models import PricingCalculator

    product = ProductFactory.build(index=0)
    assert product.sku.startswith("SKU-"), "E-Commerce SKU format invalid"
    cart = CartFactory.build(index=0)
    pricing = PricingCalculator.calculate_cart(cart.items)
    assert pricing["total_amount"] > 0.0, "Pricing calculation failed"

    # 5. Telecom synthetic subscriber & CDR rating
    from domains.telecom.factories import CDRFactory, SubscriberFactory
    from domains.telecom.models import RatingEngine

    subscriber = SubscriberFactory.build(index=0)
    assert subscriber.msisdn.startswith("+1"), "Telecom MSISDN format invalid"
    cdr = CDRFactory.build_voice_cdr(0, duration_seconds=120)
    cdr_charge = RatingEngine.rate_cdr(subscriber, cdr)
    assert cdr_charge >= 0.0, "CDR rating failed"

    return (
        "Synthetic data factories checked across Airline, Healthcare, FinTech, E-Commerce, and Telecom.",
        {
            "airline_sample": f"{passenger.name} ({passenger.loyalty_tier})",
            "healthcare_sample": f"MRN: {patient.mrn} | 15kg pediatric dose: {dosage['single_dose_mg']}mg",
            "fintech_sample": f"Account: {account.account_id} | 100 USD = {fx['converted_amount']} EUR",
            "ecommerce_sample": f"SKU: {product.sku} ({product.name}) | Cart: ${pricing['total_amount']}",
            "telecom_sample": f"MSISDN: {subscriber.msisdn} (Plan: {subscriber.plan.name}) | 2min charge: ${cdr_charge}",
        },
    )


# -----------------------------------------------------------------------
# Module 3: Intentional Defect Engineering Catalogs
# -----------------------------------------------------------------------
# Domain id -> number of engineered defects its pack must document, in report order.
EXPECTED_DEFECT_COUNTS: Dict[str, int] = {
    "airline": 5,
    "healthcare": 6,
    "fintech": 6,
    "ecommerce": 6,
    "telecom": 6,
}
EXPECTED_TOTAL_DEFECTS = 29


def _defect_count(domain_id: str) -> int:
    """Number of catalogued defects in a domain pack (0 when the pack is missing)."""
    pack = domain_registry.get(domain_id)
    return len(pack.defect_catalog) if pack else 0


def _check_defect_catalogs() -> ModuleOutcome:
    counts = {domain_id: _defect_count(domain_id) for domain_id in EXPECTED_DEFECT_COUNTS}
    total_defects = sum(counts.values())

    for domain_id, expected in EXPECTED_DEFECT_COUNTS.items():
        found = counts[domain_id]
        assert found == expected, f"Expected {expected} {domain_id} defects, found {found}"
    assert total_defects == EXPECTED_TOTAL_DEFECTS, (
        f"Expected {EXPECTED_TOTAL_DEFECTS} total defects, found {total_defects}"
    )

    details: Dict[str, Any] = {f"{domain_id}_defects_count": counts[domain_id] for domain_id in counts}
    details["total_documented_defects"] = total_defects
    return (
        "Verified 29 engineered defects across Airline (5), Healthcare (6), FinTech (6), E-Commerce (6), and Telecom (6).",
        details,
    )


# -----------------------------------------------------------------------
# Module 4: Dual-Plane RAG & Groundedness Non-Fabrication Guardrail
# -----------------------------------------------------------------------
def _build_demo_rag_pipeline() -> RAGPipeline:
    """Offline RAG pipeline with one airline and one healthcare document."""
    pipeline = RAGPipeline(
        ai_provider=MockAIProvider(),
        embedding_provider=MockEmbeddingProvider(),
    )
    pipeline.ingest_document(
        document_id="AIR-DEMO-01",
        text="IATA NDC 21.3 mandates JSON/XML schemas for flight shopping, seat selection, and 3DS payments.",
        domain="airline",
    )
    pipeline.ingest_document(
        document_id="HLTH-DEMO-01",
        text="HL7 FHIR Release 4 specifies Patient, Observation, and Appointment resources under HIPAA Safe Harbor.",
        domain="healthcare",
    )
    return pipeline


async def _check_rag_pipeline() -> ModuleOutcome:
    pipeline = _build_demo_rag_pipeline()

    # 1. Grounded query
    grounded_res = await pipeline.query("FHIR Patient resources", domain="healthcare")
    assert not grounded_res.refusal, "Expected grounded query to succeed"
    assert len(grounded_res.retrieved_chunks) > 0, "No chunks retrieved"

    eval_res = groundedness(grounded_res.answer, grounded_res.context_text)
    assert eval_res.passed is True, f"Groundedness check failed: {eval_res.reason}"
    assert eval_res.score >= 0.75, f"Groundedness score {eval_res.score} below threshold"

    # 2. Cross-domain non-fabrication refusal
    refused_res = await pipeline.query("IATA NDC flight shopping", domain="healthcare")
    assert refused_res.refusal is True, "Expected cross-domain query to trigger refusal"
    assert "No relevant domain knowledge" in refused_res.answer

    return (
        "Dual-plane RAG validated with grounded evidence evaluation and cross-domain refusal guardrails.",
        {
            "grounded_score": eval_res.score,
            "retrieved_chunks_count": len(grounded_res.retrieved_chunks),
            "truthful_refusal_verified": True,
        },
    )


# -----------------------------------------------------------------------
# Module 5: Rule-based QA assistants
# -----------------------------------------------------------------------
async def _run_rca_agent() -> None:
    rca_agent = DefectRCAAgent()
    rca_run = await rca_agent.execute(
        task="Analyze payment gateway failure",
        context={
            "error_msg": "ACS 3D Secure challenge timeout on payment route",
            "status_code": 504,
            "endpoint": "/payments/confirm",
        },
    )
    assert rca_run.status == "COMPLETED", "DefectRCAAgent failed"


def _run_healing_agent() -> Dict[str, Any]:
    heal_agent = UIHealingAgent()
    heal_recommendation = heal_agent.heal_selector(
        broken_selector="//div[2]/form/div[3]/button[1]",
        dom_snippet="<div class='actions'><button type='submit' class='btn btn-primary'>Confirm Booking</button></div>",
        failure_message="Timeout 30000ms waiting for getByRole('button', { name: 'Confirm Booking' })",
        target_action="click",
    )
    assert heal_recommendation["status"] == "VERIFIED", f"Expected VERIFIED, got {heal_recommendation['status']}"
    assert heal_recommendation["healed_selector"] == "page.getByRole('button', { name: 'Confirm Booking' })"
    return heal_recommendation


async def _run_reporting_agent() -> Any:
    report_agent = ReportingAgent()
    report_run = await report_agent.execute(
        task="Generate sign-off summary",
        context={
            "policy_name": "PRODUCTION_STRICT",
            "total_tests": 329,
            "passed_tests": 329,
            "failed_tests": 0,
            "quality_gate_status": "PASSED",
        },
    )
    assert report_run.status == "COMPLETED", "ReportingAgent failed"
    return report_run


async def _check_specialist_agents() -> ModuleOutcome:
    await _run_rca_agent()
    heal_recommendation = _run_healing_agent()
    report_run = await _run_reporting_agent()
    return (
        "The three rule-based assistants gave a probable cause, a locator suggestion and a template release summary; "
        "no model is called.",
        {
            "rca_diagnosis": "RCA rules returned a probable cause",
            "healed_selector": heal_recommendation["healed_selector"],
            "executive_report_generated": len(report_run.output) > 50,
        },
    )


# -----------------------------------------------------------------------
# Module 6: Regression Selector
# -----------------------------------------------------------------------
# Multi-domain diff simulation across all 5 domain packs
DEMO_DIFF_FILES = (
    "backend/app/routers/payments.py",
    "domains/healthcare/dosages.py",
    "domains/fintech/transfers.py",
    "domains/ecommerce/catalog.py",
    "domains/telecom/subscribers.py",
)


def _check_regression_selector() -> ModuleOutcome:
    diff_files = list(DEMO_DIFF_FILES)
    plan = select_regression_tests(diff_files)
    assert plan.pytest_command.startswith("pytest ")
    assert len(plan.selected_test_files) >= 5
    return (
        "Fixed rules mapped a sample list of changed files, one per domain, to the test files to run.",
        {
            "changed_files_count": len(diff_files),
            "impacted_test_files": plan.selected_test_files,
            "generated_pytest_cmd": plan.pytest_command,
        },
    )


# -----------------------------------------------------------------------
# Module 7: Multi-Signal Release Quality Gate Governance
# -----------------------------------------------------------------------
def _demo_gate_input() -> QualityGateInput:
    """Fixed sample numbers for a fully green release candidate, not a real run: all tests pass, no findings, strong RAG scores."""
    return QualityGateInput(
        total_tests=329,
        passed_tests=329,
        failed_tests=0,
        critical_defects=0,
        contract_failures=0,
        security_vulnerabilities=0,
        critical_security_vulnerabilities=0,
        pci_dss_violations=0,
        rag_groundedness_score=0.96,
        rag_context_relevance_score=0.92,
        rag_citation_accuracy_score=0.95,
        rag_truthful_refusal_score=0.98,
    )


def _check_quality_gate() -> ModuleOutcome:
    policy = PRESET_POLICIES["PRODUCTION_STRICT"]
    gate_res = evaluate_policy_gate(_demo_gate_input(), policy=policy)
    assert gate_res.passed is True, "Expected gate to pass"
    assert gate_res.status == "PASSED", f"Gate status was {gate_res.status}"
    assert len(gate_res.violations) == 0, f"Found unexpected violations: {gate_res.violations}"
    return (
        "PRODUCTION_STRICT policy evaluated on fixed sample numbers (tests, security, contracts, RAG) -> APPROVED.",
        {
            "policy_tier": policy.name,
            "gate_verdict": gate_res.status,
            "pass_rate": f"{gate_res.pass_rate * 100:.1f}%",
            "violations_count": len(gate_res.violations),
        },
    )


# The 7 modules in run/report order: (module_id, title, check).
DEMO_MODULES: Tuple[Tuple[str, str, ModuleCheck], ...] = (
    ("M1_DOMAIN_REGISTRY", "Multi-Domain Registry & Per-Request Domain Selection", _check_domain_registry),
    ("M2_DATA_FACTORIES", "Synthetic Test Data Generation Across Domains", _check_data_factories),
    ("M3_DEFECT_ENGINEERING", "Intentional Defect Engineering Catalogs", _check_defect_catalogs),
    ("M4_RAG_PIPELINE", "Dual-Plane RAG & Groundedness Non-Fabrication Guardrail", _check_rag_pipeline),
    (
        "M5_SPECIALIST_AGENTS",
        "Rule-based QA assistants (RCA, locator suggestion, release summary)",
        _check_specialist_agents,
    ),
    ("M6_REGRESSION_SELECTOR", "Regression Selector (changed files to test files)", _check_regression_selector),
    ("M7_QUALITY_GATE", "Multi-Signal Release Quality Gate Governance", _check_quality_gate),
)


def _summarize_report(results: List[DemoModuleResult], total_duration_ms: float) -> PortfolioDemoReport:
    """Roll module results up into the overall report (PASSED only if every module passed)."""
    passed_count = sum(1 for r in results if r.status == "PASSED")
    failed_count = len(results) - passed_count
    return PortfolioDemoReport(
        total_modules=len(results),
        passed_modules=passed_count,
        failed_modules=failed_count,
        total_duration_ms=total_duration_ms,
        modules=results,
        overall_status="PASSED" if failed_count == 0 else "FAILED",
    )


async def run_portfolio_demonstration(verbose: bool = True) -> PortfolioDemoReport:
    """Executes the full end-to-end portfolio demonstration across all 7 QE modules."""
    start_total = time.perf_counter()
    results: List[DemoModuleResult] = []
    for module_id, title, check in DEMO_MODULES:
        results.append(await _run_module(module_id, title, check))

    report = _summarize_report(results, _elapsed_ms(start_total))
    if verbose:
        print_formatted_demo_report(report)
    return report


def print_formatted_demo_report(report: PortfolioDemoReport) -> None:
    """Formats and prints executive summary table to terminal."""
    print("\n" + "=" * 76)
    print("🏆  QA INTELLIGENCE HUB — COMPREHENSIVE PORTFOLIO DEMONSTRATION")
    print("=" * 76)
    print(
        f"Overall Status:   {'🟢 ' + report.overall_status if report.overall_status == 'PASSED' else '🔴 ' + report.overall_status}"
    )
    print(f"Modules Passed:   {report.passed_modules}/{report.total_modules}")
    print(f"Total Latency:    {report.total_duration_ms:.2f} ms")
    print("-" * 76)

    for i, mod in enumerate(report.modules, start=1):
        status_icon = "✅" if mod.status == "PASSED" else "❌"
        print(f"\n[{i}/7] {status_icon} {mod.title} ({mod.elapsed_ms}ms)")
        print(f"      Summary: {mod.summary}")
        if mod.details:
            for k, v in mod.details.items():
                print(f"      • {k}: {v}")

    print("\n" + "=" * 76)
    if report.overall_status == "PASSED":
        print("🌟 All 7 local demo modules passed (in memory, synthetic data).")
    else:
        print("⚠️ One or more portfolio demonstration modules failed.")
    print("=" * 76 + "\n")


def report_to_json_dict(report: PortfolioDemoReport) -> Dict[str, Any]:
    """The ``--json`` output shape of a demonstration report."""
    return {
        "overall_status": report.overall_status,
        "total_modules": report.total_modules,
        "passed_modules": report.passed_modules,
        "failed_modules": report.failed_modules,
        "total_duration_ms": report.total_duration_ms,
        "modules": [
            {
                "module_id": m.module_id,
                "title": m.title,
                "status": m.status,
                "elapsed_ms": m.elapsed_ms,
                "summary": m.summary,
                "details": m.details,
            }
            for m in report.modules
        ],
    }


def run_cli() -> int:
    parser = argparse.ArgumentParser(description="QA Intelligence Hub — Comprehensive Portfolio Demonstration Runner")
    parser.add_argument("--json", action="store_true", help="Output results as JSON")
    args = parser.parse_args()

    report = asyncio.run(run_portfolio_demonstration(verbose=not args.json))

    if args.json:
        print(json.dumps(report_to_json_dict(report), indent=2))

    return 0 if report.overall_status == "PASSED" else 1


if __name__ == "__main__":
    sys.exit(run_cli())
