"""The test layers behind ``GET /qa/layers`` and the simulated runner.

One table holds each layer's id, name, path and text. The two views differ only
in ``test_count``:

* catalog view (``include_all=true``): every layer, with the number of entries
  the master catalog lists for it (``summary.by_layer``), 0 when there is none;
* simulated runner: nine layers, with the number of example results the runner
  generates for each. These are not counts of real tests.
"""

from typing import Any, Dict, List, Tuple

# (layer key in the catalog, example results of the simulated runner or 0 when it has none, layer)
_LAYERS: Tuple[Tuple[str, int, Dict[str, str]], ...] = (
    (
        "DATABASE",
        10,
        {
            "id": "database",
            "name": "Database Invariants",
            "path": "tests/database/",
            "description": "Foreign keys, transaction rollbacks, uniqueness, atomic inventory, and RAG chunk persistence",
            "layer_type": "Data Integrity",
        },
    ),
    (
        "REGRESSION",
        12,
        {
            "id": "regression",
            "name": "Regression Selector",
            "path": "tests/regression/",
            "description": "Git diff impact analysis, multi-file PR union resolution, and tag filtering",
            "layer_type": "Impact Analysis",
        },
    ),
    (
        "CONTRACT",
        5,
        {
            "id": "contract",
            "name": "OpenAPI Contract",
            "path": "tests/contract/",
            "description": "OpenAPI schema adherence, catalog schemas, and parameter boundary contracts",
            "layer_type": "Contract Governance",
        },
    ),
    (
        "UNIT",
        22,
        {
            "id": "unit",
            "name": "Unit & Quality Gate",
            "path": "tests/unit/",
            "description": "Policy engine math, parsers (JUnit/Playwright), test data factories, and AI unit logic",
            "layer_type": "Component Unit",
        },
    ),
    (
        "API",
        41,
        {
            "id": "api",
            "name": "REST API Suite",
            "path": "tests/api/",
            "description": "Flight search, bookings, simulated 3DS payments, ancillaries, cancellations, and defect injection",
            "layer_type": "Integration API",
        },
    ),
    (
        "SECURITY",
        15,
        {
            "id": "security",
            "name": "Security & RBAC",
            "path": "tests/security/",
            "description": "SQL injection, XSS sanitization, card number masking, JWT validation, and access to other users' records",
            "layer_type": "AppSec Verification",
        },
    ),
    (
        "AI_RAG",
        22,
        {
            "id": "ai",
            "name": "AI & RAG Platform",
            "path": "tests/ai/",
            "description": "Provider abstraction, groundedness evaluator, RAG benchmark questions, and MCP tool protocols",
            "layer_type": "AI Reliability",
        },
    ),
    (
        "AGENTS",
        10,
        {
            "id": "agents",
            "name": "Rule-based QA assistants",
            "path": "tests/agents/",
            "description": "Fixed-rule assistants (no language model): failure diagnosis, locator suggestion, "
            "release summary, and payload pattern checks",
            "layer_type": "Assistant checks",
        },
    ),
    (
        "DOMAIN_PACK",
        0,
        {
            "id": "domain",
            "name": "Domain Packs",
            "path": "tests/domains/",
            "description": "Synthetic domain rules: airline, healthcare (HL7 FHIR inspired), fintech (ISO 20022 inspired), "
            "e-commerce, telecom",
            "layer_type": "Domain Engineering",
        },
    ),
    (
        "UI_E2E",
        0,
        {
            "id": "ui",
            "name": "Playwright UI & E2E",
            "path": "tests/ui/",
            "description": "Playwright browser automation: bookings, payment flows, locator suggestions, multi-domain E2E journeys",
            "layer_type": "End-to-End UI",
        },
    ),
    (
        "PERFORMANCE",
        3,
        {
            "id": "performance",
            "name": "Performance Benchmarks",
            "path": "tests/performance/",
            "description": "Latency percentiles (p95 < 250ms), concurrent load throughput, and observability overhead",
            "layer_type": "Performance SLA",
        },
    ),
    (
        "CORE",
        0,
        {
            "id": "core",
            "name": "Core & Resilience",
            "path": "tests/",
            "description": "Tests outside the other folders: governance controls and fault handling (tests/resilience/)",
            "layer_type": "Platform Core",
        },
    ),
)


def _with_count(layer: Dict[str, str], test_count: int) -> Dict[str, Any]:
    # Key order is part of the answer's bytes: test_count follows path.
    head = {key: layer[key] for key in ("id", "name", "path")}
    return {**head, "test_count": test_count, **{key: layer[key] for key in ("description", "layer_type")}}


def full_test_layers(by_layer: Dict[str, int]) -> List[Dict[str, Any]]:
    """Every test layer with its catalog count from ``by_layer``; 0 for a layer the catalog does not list."""
    return [_with_count(layer, by_layer.get(key, 0)) for key, _, layer in _LAYERS]


def simulated_layers() -> List[Dict[str, Any]]:
    """The layers of the simulated runner with the number of example results it generates for each."""
    return [_with_count(layer, examples) for _, examples, layer in _LAYERS if examples]
