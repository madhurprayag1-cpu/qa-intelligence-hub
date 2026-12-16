"""App-level rate limits shared across serverless instances (wave 21, RL1).

Budgets, per client IP, in Preview and Production only (is_production_runtime()):

* ``/ai/*``: 20 requests per minute, every method, one bucket for all /ai routes;
* ``POST /qa/*``: 30 requests per minute, one bucket for every POST under /qa
  (GET, HEAD and OPTIONS are not counted).

Over budget: HTTP 429, ``{"detail": "Request limit exceeded. Please retry later."}``
and ``Retry-After`` = whole seconds to the end of the current window (>= 1).
Limits come from RATE_LIMIT_* environment variables (RateLimitSettings).

Store: a fixed-window counter per (bucket, client key, window start) in the
Postgres table ``rate_limit_counters``, raised with one atomic
``INSERT ... ON CONFLICT DO UPDATE ... RETURNING``. The app runs on Vercel
serverless functions, so an in-process counter would only hold per instance;
the shared table makes the budget hold across instances. Trade-offs (accepted
in DECISIONS D1): a fixed window lets a client send up to 2x the limit across a
window edge; each limited request costs one extra short database transaction.

Fallback (RL-6): when the table or database is unavailable the limiter uses the
in-process store of ProductionSafetyMiddleware with the same limits (per
instance), logs one warning without the client IP, and never fails the request.

Privacy (RL-7): only ``client_key`` = HMAC-SHA256(client IP) is stored, keyed
with a value derived from the existing JWT secret (no new secret). Rows older
than two windows are deleted opportunistically (every Nth counted request).
"""

from __future__ import annotations

import hashlib
import hmac
import ipaddress
import logging
import math
import os
import secrets
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass

from fastapi import HTTPException, Request
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core import auth
from app.core.config import BASE_DIR
from app.core.production_safety import ProductionSafetyMiddleware, is_production_runtime
from app.db.database import get_db
from app.models.rate_limit import RATE_LIMIT_COUNTERS

logger = logging.getLogger("qahub.rate_limit")

RATE_LIMIT_DETAIL = "Request limit exceeded. Please retry later."
AI_BUCKET = "/ai/*"
QA_POST_BUCKET = "POST /qa/*"

# Client IP on Vercel. Source: Vercel docs, "Request headers",
# https://vercel.com/docs/headers/request-headers (page last updated 2025-12-13,
# read 2026-12-16): Vercel overwrites ``x-forwarded-for`` with the public IP of
# the client "to prevent IP spoofing"; ``x-vercel-forwarded-for`` is identical
# but is not overwritten by a proxy in front of Vercel; ``x-real-ip`` is
# identical too. So we read those two Vercel-set headers, never the
# client-controllable entries of a raw X-Forwarded-For chain, and only when
# running on Vercel (off Vercel any client could send them).
VERCEL_CLIENT_IP_HEADERS = ("x-vercel-forwarded-for", "x-real-ip")

# After the shared store fails, this instance uses only the fallback for this long.
STORE_RETRY_SECONDS = 30.0

# Domain-separation label for the HMAC key derived from the JWT secret.
_CLIENT_KEY_LABEL = b"qa-hub/rate-limit/client-ip/v1"

_UPSERT = text(
    f"INSERT INTO {RATE_LIMIT_COUNTERS} (bucket, client_key, window_start, request_count) "
    "VALUES (:bucket, :client_key, :window_start, 1) "
    "ON CONFLICT (bucket, client_key, window_start) "
    f"DO UPDATE SET request_count = {RATE_LIMIT_COUNTERS}.request_count + 1 "
    "RETURNING request_count"
)
_DELETE_OLD = text(f"DELETE FROM {RATE_LIMIT_COUNTERS} WHERE bucket = :bucket AND window_start < :cutoff")


class RateLimitSettings(BaseSettings):
    """RATE_LIMIT_AI_PER_MINUTE, RATE_LIMIT_QA_POST_PER_MINUTE, RATE_LIMIT_WINDOW_SECONDS, ..."""

    ai_per_minute: int = Field(default=20, ge=1)
    qa_post_per_minute: int = Field(default=30, ge=1)
    window_seconds: int = Field(default=60, ge=1)
    # Delete expired rows on every Nth counted request of an instance.
    cleanup_every: int = Field(default=50, ge=1)

    model_config = SettingsConfigDict(
        env_prefix="RATE_LIMIT_",
        env_file=(BASE_DIR / ".env", ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
        hide_input_in_errors=True,
    )


rate_limit_settings = RateLimitSettings()


@dataclass(frozen=True)
class RateLimitRule:
    bucket: str
    limit: int
    window_seconds: int


@dataclass(frozen=True)
class RateLimitDecision:
    allowed: bool
    retry_after: int  # whole seconds to the window end, >= 1
    count: int  # requests counted for this client in the window, this one included
    source: str  # "shared" (database) or "fallback" (in-process)


def ai_rule() -> RateLimitRule:
    return RateLimitRule(AI_BUCKET, rate_limit_settings.ai_per_minute, rate_limit_settings.window_seconds)


def qa_post_rule() -> RateLimitRule:
    return RateLimitRule(QA_POST_BUCKET, rate_limit_settings.qa_post_per_minute, rate_limit_settings.window_seconds)


def _on_vercel() -> bool:
    return bool(os.getenv("VERCEL", "").strip() or os.getenv("VERCEL_ENV", "").strip())


def _valid_ip(value: str | None) -> str | None:
    candidate = (value or "").split(",")[0].strip()
    try:
        return str(ipaddress.ip_address(candidate))
    except ValueError:
        return None


def client_ip(request: Request) -> str:
    """The client IP to budget: the Vercel-set header on Vercel, else the socket peer."""
    if _on_vercel():
        for header in VERCEL_CLIENT_IP_HEADERS:
            ip = _valid_ip(request.headers.get(header))
            if ip:
                return ip
    return request.client.host if request.client else "unknown"


# Namespace mixed into every client key. Empty in a deployment, so every
# instance computes the same key; reset_rate_limits() (tests) moves it to a new
# random value, so counts left from an earlier test, or another test process
# on the same database, never carry over. The old rows age out by cleanup.
_namespace = ""
_namespace_lock = threading.Lock()


def _reset_namespace() -> None:
    global _namespace
    with _namespace_lock:
        _namespace = secrets.token_hex(8)


def client_key(ip: str) -> str:
    """HMAC-SHA256 of the IP (hex). The key is derived from the JWT secret; the IP is never stored."""
    key = hmac.new(auth.JWT_SECRET.encode("utf-8"), _CLIENT_KEY_LABEL, hashlib.sha256).digest()
    return hmac.new(key, f"{_namespace}|{ip}".encode("utf-8"), hashlib.sha256).hexdigest()


class SharedRateLimiter:
    """Fixed-window counter in the shared database, with an in-process fallback.

    ``clock`` returns Unix epoch seconds; tests inject a fake one (no sleeps).
    Any number of instances (one per serverless instance) can share one database.
    """

    def __init__(self, clock: Callable[[], float] = time.time, cleanup_every: int | None = None) -> None:
        self.clock = clock
        self.cleanup_every = cleanup_every
        self._hits = 0
        self._lock = threading.Lock()
        self._warned = False
        # After a store failure, go straight to the fallback for a short while, so
        # an unreachable database (connect timeout) does not slow every request.
        self._skip_store_until = float("-inf")

    def _cleanup_due(self) -> bool:
        every = self.cleanup_every or rate_limit_settings.cleanup_every
        with self._lock:
            self._hits += 1
            return self._hits % every == 0

    def hit(self, db: Session, rule: RateLimitRule, key: str) -> RateLimitDecision:
        """Count one request of client ``key`` in ``rule``'s bucket and decide."""
        now = self.clock()
        window = rule.window_seconds
        window_start = int(now // window) * window
        retry_after = max(1, math.ceil(window_start + window - now))
        if now < self._skip_store_until:
            return self._fallback(rule, key, now)
        try:
            count = int(
                db.execute(
                    _UPSERT, {"bucket": rule.bucket, "client_key": key, "window_start": window_start}
                ).scalar_one()
            )
            if self._cleanup_due():
                # Keep the current and the previous window; anything older is >= 2 windows old.
                db.execute(_DELETE_OLD, {"bucket": rule.bucket, "cutoff": window_start - window})
            db.commit()
        except Exception as exc:  # noqa: BLE001 - the limiter must never fail the request
            self._rollback(db)
            return self._store_failed(rule, key, now, exc)
        return RateLimitDecision(count <= rule.limit, retry_after, count, "shared")

    def unavailable(self, rule: RateLimitRule, key: str, exc: Exception) -> RateLimitDecision:
        """No session could be opened: decide with the in-process fallback."""
        return self._store_failed(rule, key, self.clock(), exc)

    def _store_failed(self, rule: RateLimitRule, key: str, now: float, exc: Exception) -> RateLimitDecision:
        self._skip_store_until = now + STORE_RETRY_SECONDS
        self._warn_once(exc)
        return self._fallback(rule, key, now)

    @staticmethod
    def _rollback(db: Session) -> None:
        try:
            db.rollback()
        except Exception:  # noqa: BLE001 - a broken connection must not fail the request either
            pass

    def _warn_once(self, exc: Exception) -> None:
        with self._lock:
            if self._warned:
                return
            self._warned = True
        # Exception class only: never the client IP, key or SQL parameters.
        logger.warning(
            "Shared rate-limit store unavailable (%s); using the in-process limiter on this instance",
            type(exc).__name__,
        )

    def _fallback(self, rule: RateLimitRule, key: str, now: float) -> RateLimitDecision:
        retry = ProductionSafetyMiddleware.in_process_hit(
            f"shared:{rule.bucket}:{key}", rule.limit, rule.window_seconds, now=now
        )
        if retry is None:
            return RateLimitDecision(True, 0, 0, "fallback")
        return RateLimitDecision(False, retry, rule.limit + 1, "fallback")


shared_limiter = SharedRateLimiter()


def _hit_with_own_session(request: Request, rule: RateLimitRule) -> RateLimitDecision:
    """Count the request in a short session of its own, opened only when the limiter runs.

    The session comes from the app's ``get_db`` provider (or its test override), so
    routes that never touch the database still open no session outside production.
    """
    provider = request.app.dependency_overrides.get(get_db, get_db)
    sessions = provider()
    try:
        db = next(sessions)
    except Exception as exc:  # noqa: BLE001 - no session: the in-process fallback still limits
        return shared_limiter.unavailable(rule, client_key(client_ip(request)), exc)
    try:
        return shared_limiter.hit(db, rule, client_key(client_ip(request)))
    finally:
        sessions.close()


def enforce_rate_limit(request: Request, rule: RateLimitRule) -> None:
    """Raise 429 when the client is over ``rule``; no-op outside production (RL-8)."""
    if not is_production_runtime():
        return
    decision = _hit_with_own_session(request, rule)
    if not decision.allowed:
        raise HTTPException(
            status_code=429,
            detail=RATE_LIMIT_DETAIL,
            headers={"Retry-After": str(decision.retry_after)},
        )


def enforce_ai_budget(request: Request) -> None:
    """Router dependency: every /ai/* request (any method) shares one budget."""
    enforce_rate_limit(request, ai_rule())


def enforce_qa_post_rate_limit(request: Request) -> None:
    """Router dependency: every POST under /qa shares one budget; other methods are not counted."""
    if request.method.upper() != "POST":
        return
    enforce_rate_limit(request, qa_post_rule())


# Existing test fixtures call ProductionSafetyMiddleware.reset_rate_limits();
# make that reset this shared store too.
ProductionSafetyMiddleware.register_reset_hook(_reset_namespace)
