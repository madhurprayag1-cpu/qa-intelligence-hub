"""Narrow external-worker scope, distinct from paid and historical pilot policies.

The path allowlist is a prefilter only. Domain modules may contain protected
operations; the external worker and independent diff reviewer must reject
sensitive auth, payment, ledger, privacy, security and other high-risk changes
within otherwise eligible paths.
"""

from __future__ import annotations

import re
from pathlib import PurePosixPath

from delivery.domain_router import SUPPORTED_DOMAINS, RoutingDecision

EXTERNAL_SCOPE_VERSION = "selected-domain-external-v1"
_PROTECTED = (
    "auth",
    "payment",
    "security",
    "secret",
    "credential",
    "release",
    "gate",
    "migration",
    "deploy",
    "governance",
    "policy",
    "delivery",
    "config",
    "privacy",
    "ownership",
    "database",
    "db_source",
    "ledger",
    "transfer",
    "fraud",
    "kyc",
    "aml",
    "dosage",
    "masking",
)
_DOMAIN_NAMES = {
    "airline": ("airline", "flight", "airport", "booking", "seat", "ancillary"),
    "healthcare": ("healthcare",),
    "fintech": ("fintech",),
    "ecommerce": ("ecommerce",),
    "telecom": ("telecom",),
}
_ROUTERS = {
    "airline": {"airlines", "airports", "bookings", "flight_search", "flights"},
    "healthcare": {"healthcare"},
    "fintech": {"fintech"},
    "ecommerce": {"ecommerce"},
    "telecom": {"telecom"},
}
_SCHEMAS = {
    "airline": {"airline", "airport", "booking", "flight", "flight_search"},
    "healthcare": {"healthcare"},
    "fintech": {"fintech"},
    "ecommerce": {"ecommerce"},
    "telecom": {"telecom"},
}


def external_path_role(path: str, decision: RoutingDecision) -> tuple[str, str]:
    """Return one selected domain and branch owner; reject ambiguous or sensitive paths."""
    if not isinstance(path, str) or not 1 <= len(path) <= 240 or not re.fullmatch(r"[A-Za-z0-9_./-]+", path):
        raise ValueError("Invalid external path")
    p = PurePosixPath(path)
    if p.is_absolute() or p.as_posix() != path or any(part.startswith(".") for part in path.split("/")):
        raise ValueError("Noncanonical external path")
    lower = path.casefold()
    if any(term in lower for term in _PROTECTED):
        raise ValueError("Protected external path")
    selected = {decision.primary_domain, *decision.secondary_domains}
    if not selected <= set(SUPPORTED_DOMAINS):
        raise ValueError("Unknown domain")
    candidates: set[str] = set()
    role = ""
    parts = p.parts
    filename = p.stem.casefold()
    if len(parts) == 4 and parts[:3] == ("backend", "app", "routers") and p.suffix == ".py":
        role = "backend-agent"
        candidates = {domain for domain, names in _ROUTERS.items() if filename in names}
    elif len(parts) == 4 and parts[:3] == ("backend", "app", "schemas") and p.suffix == ".py":
        role = "contract-owner"
        candidates = {domain for domain, names in _SCHEMAS.items() if filename in names}
    elif len(parts) == 3 and parts[0] == "domains" and parts[1] in SUPPORTED_DOMAINS:
        if parts[2] in {"knowledge.py", "factories.py", "regression_map.py"}:
            role = "backend-agent"
            candidates = {parts[1]}
    elif len(parts) == 4 and parts[:2] == ("tests", "domains") and parts[2] in SUPPORTED_DOMAINS:
        if p.suffix == ".py" and filename.startswith("test_"):
            role = "backend-agent"
            candidates = {parts[2]}
    else:
        if len(parts) >= 3 and parts[:2] == ("frontend", "src") and parts[2] != "generated":
            if p.suffix in {".ts", ".tsx", ".css", ".js", ".jsx"}:
                role = "frontend-agent"
        elif len(parts) >= 3 and parts[:2] == ("tests", "ui") and p.suffix in {".ts", ".tsx"}:
            role = "e2e-agent"
        elif len(parts) == 3 and parts[:2] == ("tests", "api") and p.suffix == ".py" and filename.startswith("test_"):
            role = "backend-agent"
        elif (
            len(parts) == 3
            and parts[:2] == ("tests", "contract")
            and p.suffix == ".py"
            and filename.startswith("test_")
        ):
            role = "contract-owner"
        elif len(parts) == 3 and parts[:2] == ("tests", "unit") and p.suffix == ".py" and filename.startswith("test_"):
            role = "qa-engine-agent"
        if role:
            candidates = {domain for domain, names in _DOMAIN_NAMES.items() if any(name in filename for name in names)}
    if not role or len(candidates) != 1 or not candidates <= selected:
        raise ValueError("Path is not unambiguously assigned to a selected domain")
    return next(iter(candidates)), role


def normalize_external_paths(paths, decision: RoutingDecision) -> tuple[str, ...]:
    normalized = tuple(paths)
    if not normalized or len(normalized) > 20 or any(not isinstance(path, str) for path in normalized):
        raise ValueError("Expected 1–20 exact external paths")
    if len(set(normalized)) != len(normalized):
        raise ValueError("Duplicate external paths")
    for path in normalized:
        external_path_role(path, decision)
    return normalized
