"""A merge to main must not migrate the production database.

Vercel runs vercel.json ``buildCommand`` for every production build, so it must
not call the migration script or Alembic. Production migrations run only from
the migrate-production workflow that the nightly gated deploy triggers.
"""

import json
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
VERCEL = json.loads((REPO_ROOT / "vercel.json").read_text(encoding="utf-8"))


def test_build_command_does_not_migrate():
    build = VERCEL["buildCommand"]
    assert "vercel_migrate" not in build
    assert "alembic" not in build


def test_build_command_still_builds_the_frontend():
    assert VERCEL["buildCommand"] == "cd frontend && npm ci && npm run build"
    assert VERCEL["outputDirectory"] == "frontend/dist"


def test_no_vercel_hook_runs_migrations():
    """No other vercel.json command (install, ignore, dev) may migrate either."""
    for key in ("installCommand", "ignoreCommand", "devCommand"):
        value = VERCEL.get(key, "")
        assert "vercel_migrate" not in value and "alembic" not in value, key
