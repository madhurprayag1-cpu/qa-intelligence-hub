"""The full test-layer table that ``GET /qa/layers?include_all=true`` returns.

Kept apart from pipeline.py so that router module stays small. Each count
comes from the master catalog's ``summary.by_layer`` when present, else the
documented size of the layer.
"""

from typing import Any, Dict, List


def full_test_layers(by_layer: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Every test layer, with its catalog count from ``by_layer``."""
    return [
        {
            "id": "database",
            "name": "Database Invariants",
            "path": "tests/database/",
            "test_count": by_layer.get("DATABASE", 18),
            "description": "Foreign keys, transaction rollbacks, uniqueness, atomic inventory, and RAG chunk persistence",
            "layer_type": "Data Integrity",
        },
        {
            "id": "regression",
            "name": "Regression Selector",
            "path": "tests/regression/",
            "test_count": by_layer.get("REGRESSION", 12),
            "description": "Git diff impact analysis, multi-file PR union resolution, and tag filtering",
            "layer_type": "Impact Analysis",
        },
        {
            "id": "contract",
            "name": "OpenAPI Contract",
            "path": "tests/contract/",
            "test_count": by_layer.get("CONTRACT", 5),
            "description": "OpenAPI schema adherence, catalog schemas, and parameter boundary contracts",
            "layer_type": "Contract Governance",
        },
        {
            "id": "unit",
            "name": "Unit & Quality Gate",
            "path": "tests/unit/",
            "test_count": by_layer.get("UNIT", 68),
            "description": "Policy engine math, parsers (JUnit/Playwright), test data factories, and AI unit logic",
            "layer_type": "Component Unit",
        },
        {
            "id": "api",
            "name": "REST API Suite",
            "path": "tests/api/",
            "test_count": by_layer.get("API", 66),
            "description": "Full SUT flight search, bookings, 3DS payments, ancillaries, cancellations, and defect injection",
            "layer_type": "Integration API",
        },
        {
            "id": "security",
            "name": "Security & RBAC",
            "path": "tests/security/",
            "test_count": by_layer.get("SECURITY", 41),
            "description": "SQL injection, XSS sanitization, PCI DSS PAN masking, JWT validation, and IDOR protection",
            "layer_type": "AppSec Verification",
        },
        {
            "id": "ai",
            "name": "AI & RAG Platform",
            "path": "tests/ai/",
            "test_count": by_layer.get("AI_RAG", 67),
            "description": "Provider abstraction, groundedness evaluator, hallucination detection, 10D RAG dataset, and MCP tool protocols",
            "layer_type": "AI Reliability",
        },
        {
            "id": "agents",
            "name": "Specialist Agents",
            "path": "tests/agents/",
            "test_count": by_layer.get("AGENTS", 44),
            "description": "Defect RCA agent benchmark accuracy and Security Testing Agent attack vector probes",
            "layer_type": "Agentic Evaluation",
        },
        {
            "id": "domain",
            "name": "Domain Packs",
            "path": "domains/",
            "test_count": by_layer.get("DOMAIN_PACK", 83),
            "description": "Multi-industry domain validation: Airline NDC, Healthcare HL7/FHIR, Fintech ISO20022, Ecommerce, Telecom",
            "layer_type": "Domain Engineering",
        },
        {
            "id": "ui",
            "name": "Playwright UI & E2E",
            "path": "tests/ui/",
            "test_count": by_layer.get("UI_E2E", 66),
            "description": "Playwright browser automation: bookings, payment flows, self-healing, multi-domain E2E journeys",
            "layer_type": "End-to-End UI",
        },
        {
            "id": "performance",
            "name": "Performance Benchmarks",
            "path": "tests/performance/",
            "test_count": by_layer.get("PERFORMANCE", 6),
            "description": "Latency percentiles (p95 < 250ms), concurrent load throughput, and observability overhead",
            "layer_type": "Performance SLA",
        },
    ]
