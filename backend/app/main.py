import math
import os
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING, Any

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.core.config import settings, validate_settings
from app.core.errors import UnhandledErrorMiddleware, register_error_handlers
from app.core.observability import ObservabilityMiddleware, configure_logging
from app.core.production_safety import ProductionSafetyMiddleware, is_production_runtime

if TYPE_CHECKING:
    from sentry_sdk.types import Event, Hint

# Logging first, so a refused configuration below is logged as JSON too.
configure_logging(settings.log_level)
# Refuse to boot with an invalid QA_DOMAIN anywhere, or, in a deployed
# environment, with a non-PostgreSQL DATABASE_URL or an unknown AI_PROVIDER.
validate_settings(settings, deployed=is_production_runtime())
from app.db.database import engine
from app.routers import (
    ai,
    airlines,
    airports,
    auth,
    bookings,
    defects,
    flight_search,
    flights,
    health,
    healthcare,
    ecommerce,
    llm_eval,
    fintech,
    payments,
    qa,
    quality_gate,
    telecom,
)


# --- Optional error tracking (Sentry) ----------------------------------------
# Off unless SENTRY_DSN is set (docs/OBSERVABILITY_SETUP.md). No PII leaves the
# process: send_default_pii=False, no request bodies or local variables are
# captured, and _sentry_before_send strips what could still carry secrets.
_SENSITIVE_HEADERS = frozenset({"authorization", "proxy-authorization", "cookie", "set-cookie", "x-api-key"})


def _strip_query(url: Any) -> Any:
    return url.split("?", 1)[0] if isinstance(url, str) else url


def _sentry_before_send(event: "Event", _hint: "Hint") -> "Event":
    """Drop request bodies, cookies, auth headers and query strings from an event."""
    # The event is edited as plain JSON-like data, so its parts are read untyped.
    request: Any = event.get("request")
    if isinstance(request, dict):
        for key in ("data", "cookies", "query_string"):
            request.pop(key, None)
        request["url"] = _strip_query(request.get("url"))
        if request["url"] is None:
            request.pop("url")
        headers = request.get("headers")
        if isinstance(headers, dict):
            request["headers"] = {
                name: value for name, value in headers.items() if name.lower() not in _SENSITIVE_HEADERS
            }
    breadcrumbs: Any = event.get("breadcrumbs")
    values = breadcrumbs.get("values") if isinstance(breadcrumbs, dict) else breadcrumbs
    if isinstance(values, list):
        for crumb in values:
            data = crumb.get("data") if isinstance(crumb, dict) else None
            if isinstance(data, dict) and "url" in data:
                data["url"] = _strip_query(data["url"])
    return event


def _traces_sample_rate(raw: str | None) -> float:
    """SENTRY_TRACES_SAMPLE_RATE as a float in [0, 1]; 0 when unset or invalid."""
    try:
        rate = float(raw) if raw else 0.0
    except ValueError:
        return 0.0
    if math.isnan(rate):
        return 0.0
    return min(max(rate, 0.0), 1.0)


def init_sentry(env: Mapping[str, str] = os.environ) -> bool:
    """Initialise sentry-sdk only when SENTRY_DSN is set. Returns True if it did."""
    dsn = (env.get("SENTRY_DSN") or "").strip()
    if not dsn:
        return False
    import sentry_sdk

    sentry_sdk.init(
        dsn=dsn,
        environment=env.get("VERCEL_ENV") or env.get("ENVIRONMENT") or "development",
        release=env.get("VERCEL_GIT_COMMIT_SHA") or None,
        send_default_pii=False,
        max_request_body_size="never",
        include_local_variables=False,
        traces_sample_rate=_traces_sample_rate(env.get("SENTRY_TRACES_SAMPLE_RATE")),
        before_send=_sentry_before_send,
    )
    return True


# Before the app is built, so Sentry's FastAPI/Starlette integrations hook in.
init_sentry()


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    """Process start and stop hooks (replaces the deprecated @app.on_event).

    Startup runs no schema DDL in any environment: Alembic owns the schema.
    entrypoint.sh and render_start.sh run ``alembic upgrade head`` before the
    server starts. Vercel builds never migrate; production migrations run only
    in the nightly gated deploy (migrate-production.yml runs
    ``vercel_migrate.py --apply`` before promotion). Shutdown closes the
    pooled database connections so a stopping process does not leave them
    open on the server.
    """
    yield
    engine.dispose()


app = FastAPI(
    lifespan=lifespan,
    title=settings.app_name,
    version=settings.app_version,
    description="Backend API for the QA Intelligence Hub platform.",
)

register_error_handlers(app)

# add_middleware wraps the app, so the LAST one added is the OUTERMOST.
# Request flow: Observability (request ID) -> CORS -> UnhandledError (JSON 500)
# -> ProductionSafety -> routes. Every response, including a 500, therefore
# carries CORS headers and an X-Request-ID.
app.add_middleware(ProductionSafetyMiddleware)
app.add_middleware(UnhandledErrorMiddleware)
app.add_middleware(
    CORSMiddleware,
    # Exact origins only. The previous *.vercel.app regex trusted arbitrary
    # preview projects and user-controlled Vercel subdomains.
    allow_origins=settings.cors_origins,
    allow_credentials=False,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["*"],
)
app.add_middleware(ObservabilityMiddleware)

app.include_router(health.router)
app.include_router(auth.router)
app.include_router(airlines.router)
app.include_router(airports.router)
app.include_router(flights.router)
app.include_router(flight_search.router)
app.include_router(bookings.router)
app.include_router(payments.router)
app.include_router(ai.router)
app.include_router(defects.router)
app.include_router(quality_gate.router)
app.include_router(qa.router)
app.include_router(llm_eval.router)
app.include_router(healthcare.router)
app.include_router(fintech.router)
app.include_router(ecommerce.router)
app.include_router(telecom.router)
