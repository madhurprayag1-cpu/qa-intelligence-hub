"""Fail-closed safety boundary for the public production demo.

The production demo is intentionally browseable without a login wall. Only a
small, reviewed allowlist of non-persistent POST operations is available.
State-changing and sensitive data endpoints are denied at the application edge.
The in-process limiter is defense-in-depth; use Vercel Firewall for distributed
edge rate limiting across serverless instances. The /ai/* and POST /qa/* budgets
are enforced across instances by app/core/rate_limit.py (Postgres counters),
which falls back to this in-process store when the database is unavailable.
"""

from collections import defaultdict, deque
from collections.abc import Callable
import math
import os
import re
import threading
import time

from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request

from app.core.config import settings


# Environment names that explicitly mean "not a public deployment". Any other
# explicit value (staging, prd, a typo, ...) is treated as production.
DEVELOPMENT_ENVIRONMENTS = frozenset({"development", "dev", "local", "test", "testing", "ci"})

# Markers set by hosting platforms at runtime. An instance that carries one is
# reachable from the internet, so it always gets the production policy, even if
# ENVIRONMENT/APP_ENV are missing or say "development".
HOSTED_RUNTIME_MARKERS = (
    "RENDER",  # Render
    "K_SERVICE",  # Google Cloud Run
    "FLY_APP_NAME",  # Fly.io
    "RAILWAY_ENVIRONMENT_NAME",  # Railway
    "DYNO",  # Heroku
    "AWS_LAMBDA_FUNCTION_NAME",  # AWS Lambda
    "WEBSITE_SITE_NAME",  # Azure App Service and Azure Functions
    "CONTAINER_APP_NAME",  # Azure Container Apps
)


def _env(name: str) -> str:
    return os.getenv(name, "").strip().lower()


def is_production_runtime() -> bool:
    """Decide whether the public-demo production policy applies. Fails closed.

    Production unless every signal says development:
    * ENVIRONMENT (via settings, which also reads backend/.env) or APP_ENV set to
      anything outside DEVELOPMENT_ENVIRONMENTS;
    * any Vercel runtime (VERCEL or VERCEL_ENV set) other than ``vercel dev``
      (VERCEL_ENV=development), including a Vercel deploy with no ENVIRONMENT;
    * any other hosting-platform marker in HOSTED_RUNTIME_MARKERS.
    The backend Docker image sets ENVIRONMENT=production; local compose files
    and the test suite set a development value explicitly.
    """
    declared = [settings.environment.strip().lower()]
    if _env("APP_ENV"):
        declared.append(_env("APP_ENV"))
    if any(value not in DEVELOPMENT_ENVIRONMENTS for value in declared):
        return True

    vercel_env = _env("VERCEL_ENV")
    if (vercel_env or _env("VERCEL")) and vercel_env != "development":
        return True

    return any(_env(marker) for marker in HOSTED_RUNTIME_MARKERS)


# Public POSTs are intentionally limited to computation/query operations that
# do not write database records or change shared application state.
PUBLIC_READ_ONLY_POST_PATHS = frozenset(
    {
        "/auth/demo-session",
        "/ai/evaluate/groundedness",
        "/ai/rag/query",
        "/ai/rca",
        "/qa/regression/impact",
        "/qa/requirements/route/suggest",
        "/qa/requirements/route/lock",
        "/qa/reporting/release-report",
        "/qa/self-heal/selector",
        "/healthcare/dosage/calculate",
        "/fintech/kyc/verify",
        "/fintech/fraud/evaluate",
        "/fintech/exchange/calculate",
        "/ecommerce/cart/validate",
    }
)

# Deny public reads that could expose user, financial, clinical, or operational
# records. Public catalogs and synthetic reference data remain accessible.
# Match by path prefix and name each public path under it as an exception.
_SENSITIVE_GET_PATTERNS = tuple(
    re.compile(pattern)
    for pattern in (
        r"^/bookings/(?!ancillaries/catalog/?$).+$",
        r"^/payments/.+$",
        r"^/healthcare/(?:patients|observations|appointments)(?:/.*)?$",
        r"^/fintech/(?:accounts|transactions)(?:/.*)?$",
        r"^/ecommerce/orders(?:/.*)?$",
        r"^/telecom/subscribers(?:/.*)?$",
        r"^/qa/production/incidents(?:/.*)?$",
        r"^/qa/requirements/[^/]+(?:/test-plan)?$",
        r"^/qa/runtime/metrics$",
    )
)

_BLOCKED_HEADERS = {b"x-simulate-defect", b"x-user-role", b"x-user-id"}


class ProductionSafetyMiddleware(BaseHTTPMiddleware):
    """Apply public-demo access policy and per-process request throttling."""

    WINDOW_SECONDS = 60.0
    MAX_REQUESTS_PER_WINDOW = 30
    _windows: dict[str, deque[float]] = defaultdict(deque)
    _lock = threading.Lock()
    # Other limiter state to clear with reset_rate_limits (app/core/rate_limit.py
    # registers its shared store here, so existing test fixtures reset both).
    _reset_hooks: list[Callable[[], None]] = []

    @classmethod
    def reset_rate_limits(cls) -> None:
        """Clear limiter state; intended for deterministic automated tests."""
        with cls._lock:
            cls._windows.clear()
        for hook in list(cls._reset_hooks):
            hook()

    @classmethod
    def register_reset_hook(cls, hook: Callable[[], None]) -> None:
        """Run ``hook`` on every reset_rate_limits() call (registered once)."""
        if hook not in cls._reset_hooks:
            cls._reset_hooks.append(hook)

    @classmethod
    def in_process_hit(cls, key: str, limit: int, window_seconds: float, now: float | None = None) -> int | None:
        """Count one request for ``key`` in this process's sliding window.

        Returns None when the request is within ``limit`` per ``window_seconds``,
        else the whole seconds (>= 1) until the oldest counted request leaves the
        window. ``now`` defaults to time.monotonic(); a caller that passes its own
        clock must use the same clock for every call with that key.
        """
        current = time.monotonic() if now is None else now
        with cls._lock:
            window = cls._windows[key]
            while window and current - window[0] >= window_seconds:
                window.popleft()
            if len(window) >= limit:
                return max(1, math.ceil(window[0] + window_seconds - current))
            window.append(current)
            return None

    @staticmethod
    def _secure_headers(response):
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        return response

    @classmethod
    def _rate_limited(cls, request: Request, path: str) -> bool:
        client_ip = request.client.host if request.client else "unknown"
        key = f"{client_ip}:{path}"
        return cls.in_process_hit(key, cls.MAX_REQUESTS_PER_WINDOW, cls.WINDOW_SECONDS) is not None

    async def dispatch(self, request: Request, call_next):
        if not is_production_runtime():
            return self._secure_headers(await call_next(request))

        method = request.method.upper()
        path = request.url.path

        # Never honor test-only defect or caller-supplied role headers in prod.
        request.scope["headers"] = [
            (name, value) for name, value in request.scope.get("headers", []) if name.lower() not in _BLOCKED_HEADERS
        ]

        if method in {"GET", "HEAD"} and any(pattern.fullmatch(path) for pattern in _SENSITIVE_GET_PATTERNS):
            return self._secure_headers(JSONResponse(status_code=404, content={"detail": "Not found"}))

        if method in {"POST", "PUT", "PATCH", "DELETE"}:
            if method != "POST" or path not in PUBLIC_READ_ONLY_POST_PATHS:
                return self._secure_headers(
                    JSONResponse(
                        status_code=403,
                        content={"detail": "This operation is disabled in the public production demo."},
                    )
                )
            if self._rate_limited(request, path):
                return self._secure_headers(
                    JSONResponse(
                        status_code=429,
                        content={"detail": "Request limit exceeded. Please retry later."},
                        headers={"Retry-After": str(int(self.WINDOW_SECONDS))},
                    )
                )

        return self._secure_headers(await call_next(request))
