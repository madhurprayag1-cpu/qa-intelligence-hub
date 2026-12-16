import json
import logging
import re
import sys
import time
import uuid
from collections import deque
from datetime import datetime, timezone
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import Response

logger = logging.getLogger("qahub.observability")

# A client-supplied request ID is echoed in headers, logs and error bodies, so
# only short, plain IDs are kept; anything else gets a fresh generated ID.
_REQUEST_ID_PATTERN = re.compile(r"[A-Za-z0-9._-]{1,64}")

# Attributes every LogRecord has; anything else on a record came from ``extra``.
_STANDARD_RECORD_ATTRS = frozenset(vars(logging.LogRecord("", logging.INFO, "", 0, "", None, None))) | {
    "message",
    "asctime",
    "taskName",
}


class JsonFormatter(logging.Formatter):
    """One JSON object per line, keeping the structured ``extra`` fields."""

    def format(self, record: logging.LogRecord) -> str:
        entry = {
            "timestamp": datetime.fromtimestamp(record.created, timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        for key, value in vars(record).items():
            if key not in _STANDARD_RECORD_ATTRS and not key.startswith("_") and key not in entry:
                entry[key] = value
        if record.exc_info:
            entry["exc_info"] = self.formatException(record.exc_info)
        return json.dumps(entry, default=str)


class _StderrHandler(logging.StreamHandler):
    """Writes to the current ``sys.stderr``, even if it was swapped after setup."""

    @property
    def stream(self):
        return sys.stderr

    @stream.setter
    def stream(self, _value) -> None:
        pass


def configure_logging(level: str = "INFO") -> logging.Handler:
    """Install one JSON handler on the root logger (idempotent).

    Without this, Python's last-resort handler drops INFO lines and every
    structured ``extra`` field. Other handlers (uvicorn, pytest) are left alone.
    """
    root = logging.getLogger()
    handler = next((h for h in root.handlers if getattr(h, "_qahub_json", False)), None)
    if handler is None:
        handler = _StderrHandler()
        handler._qahub_json = True  # type: ignore[attr-defined]  # marker attribute on a stdlib handler
        handler.setFormatter(JsonFormatter())
        root.addHandler(handler)
    resolved = logging.getLevelName(level.upper()) if isinstance(level, str) else level
    root.setLevel(resolved if isinstance(resolved, int) else logging.INFO)
    return handler


def resolve_request_id(*candidates: str | None) -> str:
    """First candidate that is a plain ID (max 64 of [A-Za-z0-9._-]), else a new one."""
    for candidate in candidates:
        if candidate and _REQUEST_ID_PATTERN.fullmatch(candidate):
            return candidate
    return f"req_{uuid.uuid4().hex[:12]}"


class RuntimeMetrics:
    """Best-effort per-process request telemetry for production diagnostics.

    Serverless instances are ephemeral, so these metrics are explicitly scoped to
    the current process and must not be treated as durable monitoring history.
    """

    started_at = datetime.now(timezone.utc).isoformat()
    total_requests = 0
    error_requests = 0
    latencies_ms: deque[float] = deque(maxlen=500)

    @classmethod
    def record(cls, duration_ms: float, status_code: int) -> None:
        cls.total_requests += 1
        if status_code >= 500:
            cls.error_requests += 1
        cls.latencies_ms.append(float(duration_ms))

    @classmethod
    def snapshot(cls) -> dict:
        values = sorted(cls.latencies_ms)
        if values:
            idx = max(0, min(len(values) - 1, round(0.95 * (len(values) - 1))))
            p95 = round(values[idx], 2)
            avg = round(sum(values) / len(values), 2)
        else:
            p95 = avg = 0.0
        return {
            "scope": "process_instance",
            "started_at": cls.started_at,
            "total_requests": cls.total_requests,
            "error_requests_5xx": cls.error_requests,
            "error_rate": round(cls.error_requests / cls.total_requests, 4) if cls.total_requests else 0.0,
            "latency_sample_size": len(values),
            "avg_latency_ms": avg,
            "p95_latency_ms": p95,
        }


class ObservabilityMiddleware(BaseHTTPMiddleware):
    """
    Observability & Correlation Tracking Middleware (AGENTS.md Section 22).
    - Ensures every HTTP request has an observable X-Request-ID.
    - Measures end-to-end latency in milliseconds and attaches X-Response-Time-Ms.
    - Logs structured request metadata without exposing credentials or secrets.
    """

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        start_time = time.perf_counter()

        # Propagate a valid upstream correlation ID or generate a new one
        request_id = resolve_request_id(
            request.headers.get("x-request-id"),
            request.headers.get("x-correlation-id"),
        )

        # Store on request state for downstream handlers and agent traces
        request.state.request_id = request_id

        # Execute downstream pipeline
        try:
            response = await call_next(request)
        except Exception as exc:
            duration_ms = round((time.perf_counter() - start_time) * 1000, 2)
            logger.error(
                "Unhandled request failure",
                extra={
                    "request_id": request_id,
                    "method": request.method,
                    "path": request.url.path,
                    "duration_ms": duration_ms,
                    # Class only: the message may hold SQL bound parameters.
                    "error_type": type(exc).__name__,
                },
            )
            raise exc

        duration_ms = round((time.perf_counter() - start_time) * 1000, 2)

        # Attach observability headers to response
        response.headers["X-Request-ID"] = request_id
        response.headers["X-Response-Time-Ms"] = str(duration_ms)
        RuntimeMetrics.record(duration_ms, response.status_code)

        # One line per request. Path only: query strings may hold personal data.
        logger.info(
            "request",
            extra={
                "request_id": request_id,
                "method": request.method,
                "path": request.url.path,
                "status_code": response.status_code,
                "duration_ms": duration_ms,
            },
        )

        return response
