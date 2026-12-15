from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.core.config import settings, validate_settings
from app.core.errors import UnhandledErrorMiddleware, register_error_handlers
from app.core.observability import ObservabilityMiddleware, configure_logging
from app.core.production_safety import ProductionSafetyMiddleware, is_production_runtime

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



@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    """Process start and stop hooks (replaces the deprecated @app.on_event).

    Startup runs no schema DDL in any environment: Alembic owns the schema
    (entrypoint.sh, render_start.sh and, for production builds, vercel_migrate.py run
    ``alembic upgrade head`` before the server starts). Shutdown closes the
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
