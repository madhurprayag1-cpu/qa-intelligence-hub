"""Liveness and readiness probes.

- ``GET /health`` is the liveness probe: it never touches dependencies, so it
  stays cheap and answers even while the database is down. Restarting the
  process would not fix a database outage, so liveness must not depend on it.
- ``GET /health/ready`` is the readiness probe: it runs ``SELECT 1`` through
  the same session factory the API uses and returns 503 when the database
  cannot answer. Use it for deploy smoke checks and load-balancer routing.

Both report ``revision``: the deployed git commit SHA (``APP_REVISION``, else
``VERCEL_GIT_COMMIT_SHA``), or ``"unknown"`` when unset or not a valid SHA.

See docs/SLO.md for the targets these probes support.
"""

import logging
import time
from typing import Literal

from fastapi import APIRouter, Depends, Response, status
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.config import resolve_revision, settings
from app.core.production_safety import is_production_runtime
from app.db.database import get_db
from app.schemas.health import LivenessResponse

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/health", tags=["health"])

SERVICE_NAME = "qa-intelligence-hub-api"


class DependencyCheck(BaseModel):
    status: Literal["up", "down"]
    latency_ms: float
    error: str | None = None


class ReadinessResponse(BaseModel):
    status: Literal["ready", "not_ready"]
    service: str
    version: str
    revision: str
    checks: dict[str, DependencyCheck]


@router.get("", response_model=LivenessResponse)
async def health_check():
    """Liveness: the process is up and serving. No dependency calls."""
    return {
        "status": "healthy",
        "service": SERVICE_NAME,
        "version": settings.app_version,
        "environment": settings.environment,
        # True on the public Vercel demo, where state-changing requests are blocked.
        "public_demo_read_only": is_production_runtime(),
        # Deployed git commit SHA, or "unknown"; lets smoke checks prove which commit is live.
        "revision": deployed_revision(),
    }


def deployed_revision() -> str:
    """Validated deployed commit SHA (see config.resolve_revision)."""
    return resolve_revision(settings.app_revision, settings.vercel_git_commit_sha)


def _check_database(db: Session) -> DependencyCheck:
    started = time.perf_counter()
    try:
        if db.get_bind().dialect.name == "postgresql":
            # Transaction-scoped: reset when get_db closes the session.
            db.execute(
                text("SELECT set_config('statement_timeout', :timeout, true)"),
                {"timeout": f"{settings.health_db_statement_timeout_ms}ms"},
            )
        db.execute(text("SELECT 1")).scalar_one()
    except SQLAlchemyError as exc:
        # Log the exception type only and return a fixed message: driver
        # messages can carry host names or connection details.
        logger.error("Readiness database check failed: %s", type(exc).__name__)
        return DependencyCheck(
            status="down",
            latency_ms=_elapsed_ms(started),
            error="unavailable",
        )
    return DependencyCheck(status="up", latency_ms=_elapsed_ms(started))


def _elapsed_ms(started: float) -> float:
    return round((time.perf_counter() - started) * 1000, 2)


@router.get(
    "/ready",
    response_model=ReadinessResponse,
    responses={status.HTTP_503_SERVICE_UNAVAILABLE: {"model": ReadinessResponse}},
)
def readiness_check(response: Response, db: Session = Depends(get_db)) -> ReadinessResponse:
    """Readiness: the API can serve requests that need the database.

    Plain ``def`` so the blocking query runs in the threadpool, not on the
    event loop (see tests/unit/test_route_event_loop_safety.py).
    """
    checks = {"database": _check_database(db)}
    ready = all(check.status == "up" for check in checks.values())
    response.headers["Cache-Control"] = "no-store"
    if not ready:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return ReadinessResponse(
        status="ready" if ready else "not_ready",
        service=SERVICE_NAME,
        version=settings.app_version,
        revision=deployed_revision(),
        checks=checks,
    )
