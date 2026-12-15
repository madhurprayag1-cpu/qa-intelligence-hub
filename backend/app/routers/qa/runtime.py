"""Runtime routes: process metrics, AI provider status, runtime QA domain, serving revision."""

import os

from fastapi import APIRouter

from app.core.observability import RuntimeMetrics
from app.routers.qa._common import AUTHENTICATED
from app.schemas.qa import (
    QaAiProvidersStatus,
    QaDomainStatus,
    QaRuntimeMetrics,
    QaServingRevision,
)
from domain_registry import domain_registry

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


@router.get("/domain", response_model=QaDomainStatus)
def get_runtime_domain_status():
    """Inspects the instance's default QA domain (QA_DOMAIN or the built-in default) and registered domain packs.

    There is no runtime switch (roadmap P3-7 removed POST /qa/domain/switch and
    /qa/domain/reset): callers pass ``domain`` per request instead.
    """
    active_pack = domain_registry.get_active_domain()
    return {
        "active_domain": domain_registry.get_active_domain_id(),
        "default_domain": domain_registry._default_domain,
        "registered_domains": domain_registry.list_domain_ids(),
        "runtime_override_active": False,
        "active_domain_pack": active_pack.to_dict() if active_pack else None,
        "domains": [p.to_dict() for p in domain_registry.list_domains()],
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
