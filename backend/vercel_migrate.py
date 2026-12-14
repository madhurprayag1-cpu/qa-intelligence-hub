"""Run Alembic migrations during a Vercel build, but only for production.

Vercel sets ``VERCEL_ENV`` to ``production``, ``preview`` or ``development``.
Preview builds must never migrate a database: while Preview and Production
share one ``DATABASE_URL``, a preview build would otherwise apply unreviewed
branch migrations to the live database.

The gate fails safe: migrations run only when ``VERCEL_ENV`` is exactly
``production`` (case and surrounding spaces ignored). An unset, empty or any
other value skips them and logs why. When migrations do run and fail, the
build fails, as before.

Usage (from ``backend/``, as ``vercel.json`` ``buildCommand`` does)::

    python3 vercel_migrate.py
"""
from __future__ import annotations

import os
import subprocess
import sys
from collections.abc import Callable, Mapping, Sequence

MIGRATION_COMMAND: tuple[str, ...] = ("alembic", "upgrade", "head")
PRODUCTION = "production"


def should_run_migrations(env: Mapping[str, str]) -> bool:
    """Return True only for a Vercel production build."""
    return env.get("VERCEL_ENV", "").strip().lower() == PRODUCTION


def main(
    env: Mapping[str, str] | None = None,
    run: Callable[[Sequence[str]], int] | None = None,
) -> int:
    """Apply migrations on production builds; skip and log otherwise."""
    env = os.environ if env is None else env
    run = run or (lambda cmd: subprocess.call(list(cmd)))  # noqa: S603 - fixed command

    vercel_env = env.get("VERCEL_ENV", "").strip() or "<unset>"
    if not should_run_migrations(env):
        print(
            f"[QAH] Skipping database migrations: VERCEL_ENV={vercel_env} "
            "(migrations run only on production builds).",
            flush=True,
        )
        return 0

    print("[QAH] VERCEL_ENV=production: applying database migrations...", flush=True)
    return run(MIGRATION_COMMAND)


if __name__ == "__main__":
    sys.exit(main())
