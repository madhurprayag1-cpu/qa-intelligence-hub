"""Shared fixed-window request counters for the app-level rate limiter (wave 21, RL1).

One row per (bucket, client, window): ``request_count`` is raised atomically with
``INSERT ... ON CONFLICT DO UPDATE ... RETURNING`` by app/core/rate_limit.py, so
every serverless instance that shares the database shares the count.

Privacy (data minimisation): ``client_key`` is an HMAC-SHA256 of the client IP
keyed with a value derived from the server's JWT secret, never the raw IP.
Rows older than two windows are deleted opportunistically by the limiter.
"""

from sqlalchemy import BigInteger, Index, Integer, PrimaryKeyConstraint, String
from sqlalchemy.orm import Mapped, mapped_column

from app.db.database import Base

RATE_LIMIT_COUNTERS = "rate_limit_counters"


class RateLimitCounterModel(Base):
    __tablename__ = RATE_LIMIT_COUNTERS
    __table_args__ = (
        PrimaryKeyConstraint("bucket", "client_key", "window_start", name="pk_rate_limit_counters"),
        Index("ix_rate_limit_counters_window_start", "window_start"),
    )

    # Bucket name such as "/ai/*" or "POST /qa/*".
    bucket: Mapped[str] = mapped_column(String(64), nullable=False)
    # 64 hex chars: HMAC-SHA256 of the client IP. Never the IP itself.
    client_key: Mapped[str] = mapped_column(String(64), nullable=False)
    # Window start as whole Unix epoch seconds (a multiple of the window length).
    window_start: Mapped[int] = mapped_column(BigInteger, nullable=False, autoincrement=False)
    request_count: Mapped[int] = mapped_column(Integer, nullable=False)
