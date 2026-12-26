"""Domain packs and the registry that holds them.

- All domain packs share one harness: the same DomainPack contract, registry and QA tools.
- Packs are looked up by id, per request, with no process-wide switch.
- Adding a pack (Insurance or Logistics, for example) is not free of core edits. The pack must
  be added to the fixed list in DomainRegistry.auto_discover below and to SUPPORTED_QA_DOMAINS
  in backend/app/core/config.py. Reports also sort tests by domain in catalog_manager.py,
  ci_evidence_snapshot.py, evidence_engine.py and backend/app/core/evidence_explorer.py.
  docs/FDE_ONBOARD_A_DOMAIN.md has the full steps.
- The default domain comes from the QA_DOMAIN environment variable ('airline' when unset).
"""

import logging
import os
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable, Dict, List, Optional

logger = logging.getLogger(__name__)


class DomainCapability(str, Enum):
    """Standardized QA capabilities supported across domain packs."""

    UI_AUTOMATION = "ui_automation"
    API_TESTING = "api_testing"
    DATABASE_TESTING = "database_testing"
    CONTRACT_TESTING = "contract_testing"
    RAG_AI = "rag_ai"
    AGENTIC_QA = "agentic_qa"
    SECURITY_AUDIT = "security_audit"
    PERFORMANCE_BENCHMARK = "performance_benchmark"
    QUALITY_GATE = "quality_gate"
    DEFECT_INJECTION = "defect_injection"


@dataclass
class DomainPack:
    """
    Standard interface contract for domain packs.
    Every domain (airline, healthcare, fintech, ecommerce, telecom) implements this contract.
    """

    domain_id: str
    name: str
    version: str = "1.0.0"
    description: str = ""
    capabilities: List[DomainCapability] = field(default_factory=list)
    rag_sources: List[str] = field(default_factory=list)
    defect_catalog: Dict[str, str] = field(default_factory=dict)
    regression_patterns: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    metadata: Dict[str, Any] = field(default_factory=dict)
    factories_provider: Optional[Callable[[], Any]] = None
    rag_docs_provider: Optional[Callable[[], List[Dict[str, Any]]]] = None

    def has_capability(self, capability: DomainCapability | str) -> bool:
        cap_val = capability.value if isinstance(capability, DomainCapability) else capability
        return any(c.value == cap_val if isinstance(c, DomainCapability) else c == cap_val for c in self.capabilities)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "domain_id": self.domain_id,
            "name": self.name,
            "version": self.version,
            "description": self.description,
            "capabilities": [c.value if isinstance(c, DomainCapability) else str(c) for c in self.capabilities],
            "rag_sources": self.rag_sources,
            "defect_count": len(self.defect_catalog),
            "metadata": self.metadata,
        }


class UnsupportedDomainError(ValueError):
    """Raised when an unrecognized or unsupported domain is selected or validated."""

    pass


class DomainRegistry:
    """
    Central discovery and lifecycle manager for Domain Packs.
    Decouples the QA platform from domain-specific business rules.
    """

    def __init__(self, default_domain: str = "airline"):
        self._registry: Dict[str, DomainPack] = {}
        self._default_domain = default_domain.strip().lower()

    def register(self, pack: DomainPack) -> None:
        """Registers a domain pack in this registry."""
        self._registry[pack.domain_id.lower()] = pack

    def unregister(self, domain_id: str) -> Optional[DomainPack]:
        """Removes a domain pack from the registry."""
        return self._registry.pop(domain_id.lower(), None)

    def get(self, domain_id: str) -> Optional[DomainPack]:
        """Retrieves a registered domain pack by identifier."""
        return self._registry.get(domain_id.lower())

    def list_domains(self) -> List[DomainPack]:
        """Lists all registered domain packs."""
        return list(self._registry.values())

    def list_domain_ids(self) -> List[str]:
        """Lists IDs of all registered domain packs."""
        return list(self._registry.keys())

    def is_domain_supported(self, domain_id: str) -> bool:
        """Checks if a domain pack is registered."""
        if not domain_id or not isinstance(domain_id, str):
            return False
        return domain_id.strip().lower() in self._registry

    def validate_domain(self, domain_id: str) -> str:
        """Validates if domain_id is supported. Returns normalized domain_id or raises UnsupportedDomainError."""
        if not domain_id or not isinstance(domain_id, str):
            raise UnsupportedDomainError("Domain identifier must be a non-empty string.")
        norm = domain_id.strip().lower()
        if norm not in self._registry:
            supported = sorted(list(self._registry.keys()))
            raise UnsupportedDomainError(f"Unsupported domain '{domain_id}'. Supported domains: {supported}")
        return norm

    def get_active_domain_id(self, strict: bool = False) -> str:
        """
        Determines the instance's default active domain:
        1. QA_DOMAIN environment variable
        2. Default domain ('airline')

        There is no process-wide runtime override (roadmap P3-7 removed it):
        callers that need another domain pass it per request.

        If strict=True and configured domain is unsupported, raises UnsupportedDomainError.
        If strict=False, falls back to default domain.
        """
        raw_env = os.environ.get("QA_DOMAIN")
        if raw_env is not None and raw_env.strip():
            candidate = raw_env.strip().lower()
        else:
            candidate = self._default_domain

        if candidate in self._registry:
            return candidate

        if strict:
            supported = sorted(list(self._registry.keys()))
            raise UnsupportedDomainError(
                f"Active domain '{candidate}' is not supported. Supported domains: {supported}"
            )
        return self._default_domain

    def get_active_domain(self, strict: bool = False) -> Optional[DomainPack]:
        """Retrieves the active DomainPack instance."""
        active_id = self.get_active_domain_id(strict=strict)
        return self.get(active_id)

    def get_active_factories(self) -> Dict[str, Any]:
        """Resolves factories bound to the active domain pack."""
        pack = self.get_active_domain()
        if pack and pack.factories_provider:
            return pack.factories_provider()
        return {}

    def get_domain_summary(self) -> Dict[str, Any]:
        """Returns diagnostic overview of domain runtime status."""
        active = self.get_active_domain()
        return {
            "active_domain": self.get_active_domain_id(),
            "default_domain": self._default_domain,
            "registered_domains": self.list_domain_ids(),
            "active_capabilities": [
                c.value if hasattr(c, "value") else str(c) for c in (active.capabilities if active else [])
            ],
            "active_defect_count": len(active.defect_catalog) if active else 0,
        }

    def auto_discover(self) -> None:
        """Imports the domain packs named here; each pack registers itself. A new pack must be added to this list."""
        import importlib

        for pkg_name in ("airline", "healthcare", "fintech", "ecommerce", "telecom"):
            try:
                importlib.import_module(f"domains.{pkg_name}.domain_pack")
            except Exception:
                logger.warning("Domain pack %r could not be loaded; skipping it", pkg_name, exc_info=True)


# Global platform domain registry instance
domain_registry = DomainRegistry(default_domain="airline")
domain_registry.auto_discover()
