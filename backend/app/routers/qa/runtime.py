"""Runtime routes: process metrics, AI provider status, runtime QA domain, serving revision."""

import os

from fastapi import APIRouter

from app.core.ai_provider import provider_status
from app.core.config import settings
from app.core.observability import RuntimeMetrics
from app.routers.health import deployed_revision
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
    """Inspects AI model provider availability, active mode, and API key configurations.

    Same source as the AI provider factory and GET /ai/providers: Settings
    (AI_PROVIDER, default "mock"). Live only when the active provider has its key.
    """
    # Public endpoint: report only whether each key is configured, never any part of the key.
    return provider_status()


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
    """Read-only deployment identity for independent production release verification.

    ``serving_sha`` is the validated deployed commit, the same value as the
    ``revision`` of GET /health ("unknown" when unset or not a commit SHA).
    ``vercel_url`` is deprecated and always null.
    """
    return {
        "status": "ok",
        "application_version": settings.app_version,
        "environment": settings.environment,
        "serving_sha": deployed_revision(),
        "vercel_environment": os.getenv("VERCEL_ENV"),
        # Deprecated: kept for compatibility; the per-deployment URL is no longer exposed.
        "vercel_url": None,
        "vercel_region": os.getenv("VERCEL_REGION"),
    }
