"""Runtime routes: process metrics, AI provider status, runtime QA domain, serving revision."""

import os

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.core.observability import RuntimeMetrics
from app.routers.qa._common import AUTHENTICATED, QA_STAFF
from app.schemas.common import ErrorDetail
from app.schemas.qa import (
    QaAiProvidersStatus,
    QaDomainReset,
    QaDomainStatus,
    QaDomainSwitched,
    QaRuntimeMetrics,
    QaServingRevision,
)
from domain_registry import UnsupportedDomainError, domain_registry

router = APIRouter()

@router.get("/runtime/metrics", response_model=QaRuntimeMetrics, dependencies=[AUTHENTICATED])
def get_runtime_metrics():
    """Return explicitly process-scoped runtime telemetry for diagnostics."""
    return RuntimeMetrics.snapshot()


@router.get("/ai/providers/status", response_model=QaAiProvidersStatus)
def get_ai_providers_status():
    """Inspects AI model provider availability, active mode, and API key configurations."""
    # Public endpoint: report only whether each key is configured, never any part of the key.
    active_provider = os.environ.get("AI_PROVIDER", "gemini").lower()
    gemini_key = os.environ.get("GEMINI_API_KEY")
    anthropic_key = os.environ.get("ANTHROPIC_API_KEY")
    openai_key = os.environ.get("OPENAI_API_KEY")

    return {
        "active_provider": active_provider,
        "provider_abstraction_compliant": True,
        "current_mode": "LIVE_PROVIDER" if (gemini_key or anthropic_key or openai_key) else "HERMETIC_OFFLINE_MOCK",
        "providers": {
            "gemini": {
                "configured": bool(gemini_key),
                "role": "Primary multimodal / LLM provider",
            },
            "claude": {
                "configured": bool(anthropic_key),
                "role": "Secondary reasoning provider",
            },
            "openai": {
                "configured": bool(openai_key),
                "role": "Secondary agent provider",
            },
            "mock": {
                "configured": True,
                "role": "Isolated CI/CD & hermetic test suite fallback",
            },
        },
    }


class SwitchDomainRequest(BaseModel):
    domain: str = Field(..., max_length=100, description="Target domain pack identifier (e.g. airline, healthcare, fintech)")


@router.get("/domain", response_model=QaDomainStatus)
def get_runtime_domain_status():
    """Inspects the active runtime QA domain, default fallback, and registered domain packs."""
    active_pack = domain_registry.get_active_domain()
    return {
        "active_domain": domain_registry.get_active_domain_id(),
        "default_domain": domain_registry._default_domain,
        "registered_domains": domain_registry.list_domain_ids(),
        "runtime_override_active": domain_registry._runtime_override is not None,
        "active_domain_pack": active_pack.to_dict() if active_pack else None,
        "domains": [p.to_dict() for p in domain_registry.list_domains()],
    }


@router.post(
    "/domain/switch",
    response_model=QaDomainSwitched,
    responses={400: {"model": ErrorDetail}},
    dependencies=[QA_STAFF],
    deprecated=True,
)
def switch_active_domain(req: SwitchDomainRequest):
    """Dynamically switches runtime QA domain via DomainRegistry without code changes.

    Deprecated (roadmap P3-7): the switch is process-global, so it changes the
    default domain for every other caller on this instance. Pass ``domain`` per
    request to /ai/rag/query and /ai/rag/knowledge instead. This route will be
    removed after owner approval.
    """
    try:
        validated = domain_registry.set_active_domain(req.domain)
    except UnsupportedDomainError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    pack = domain_registry.get(validated)
    return {
        "status": "SWITCHED",
        "active_domain": validated,
        "name": pack.name if pack else validated,
        "capabilities": [
            c.value if hasattr(c, "value") else str(c)
            for c in (pack.capabilities if pack else [])
        ],
        "message": f"Runtime QA domain switched to '{validated}'.",
    }


@router.post("/domain/reset", response_model=QaDomainReset, dependencies=[QA_STAFF], deprecated=True)
def reset_active_domain():
    """Resets runtime QA domain to the environment or system default.

    Deprecated (roadmap P3-7) together with POST /qa/domain/switch: pass
    ``domain`` per request instead. This route will be removed after owner
    approval.
    """
    domain_registry.reset_active_domain()
    active = domain_registry.get_active_domain_id()
    pack = domain_registry.get(active)
    return {
        "status": "RESET",
        "active_domain": active,
        "name": pack.name if pack else active,
        "message": f"Runtime QA domain reset to '{active}'.",
    }


@router.get("/release/serving-revision", response_model=QaServingRevision)
def get_serving_revision():
    """Read-only deployment identity for independent production release verification."""
    from app.core.config import settings
    return {
        "status": "ok",
        "application_version": settings.app_version,
        "environment": settings.environment,
        "serving_sha": os.getenv("VERCEL_GIT_COMMIT_SHA") or os.getenv("GITHUB_SHA"),
        "vercel_environment": os.getenv("VERCEL_ENV"),
        "vercel_url": os.getenv("VERCEL_URL"),
        "vercel_region": os.getenv("VERCEL_REGION"),
    }
