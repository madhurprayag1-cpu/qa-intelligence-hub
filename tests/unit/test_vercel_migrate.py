"""Vercel build migration gate (backend/vercel_migrate.py).

Preview and production builds can share one DATABASE_URL, so only a
production build may run ``alembic upgrade head``. Anything else must skip.
The production-only guards are covered in test_vercel_migrate_guards.py.
"""
import json
from pathlib import Path

import pytest
import vercel_migrate
from vercel_migrate import main, should_run_migrations

REPO_ROOT = Path(__file__).resolve().parents[2]
PROD_URL = "postgresql://user:secret@db.example.com/app"


class _Recorder:
    def __init__(self):
        self.calls = []

    def __call__(self, url):
        self.calls.append(url)


@pytest.mark.parametrize("value", ["production", "PRODUCTION", " production "])
def test_production_runs_migrations(value, capsys):
    run = _Recorder()
    assert main({"VERCEL_ENV": value, "DATABASE_URL": PROD_URL}, run) == 0
    assert run.calls == ["postgresql+psycopg://user:secret@db.example.com/app"]
    assert "applying database migrations" in capsys.readouterr().out


@pytest.mark.parametrize(
    "env",
    [
        {"VERCEL_ENV": "preview"},
        {"VERCEL_ENV": "development"},
        {"VERCEL_ENV": ""},
        {"VERCEL_ENV": "prod"},
        {"VERCEL_ENV": "production-like"},
        {},
    ],
    ids=["preview", "development", "empty", "prod-alias", "lookalike", "unset"],
)
def test_non_production_skips_and_logs(env, capsys):
    run = _Recorder()
    assert main(env, run) == 0
    assert run.calls == []
    out = capsys.readouterr().out
    assert "Skipping database migrations" in out
    expected = env.get("VERCEL_ENV", "").strip() or "<unset>"
    assert f"VERCEL_ENV={expected}" in out


def test_migration_failure_fails_the_build():
    def failing(_url):
        raise RuntimeError("migration exploded")

    with pytest.raises(RuntimeError, match="migration exploded"):
        main({"VERCEL_ENV": "production", "DATABASE_URL": PROD_URL}, failing)


def test_should_run_migrations_only_for_production():
    assert should_run_migrations({"VERCEL_ENV": "production"}) is True
    assert should_run_migrations({"VERCEL_ENV": "preview"}) is False
    assert should_run_migrations({}) is False


def test_main_reads_process_environment(monkeypatch):
    monkeypatch.setenv("VERCEL_ENV", "preview")
    run = _Recorder()
    assert vercel_migrate.main(migrate=run) == 0
    assert run.calls == []


def test_vercel_build_uses_gate_not_raw_alembic():
    config = json.loads((REPO_ROOT / "vercel.json").read_text())
    build = config["buildCommand"]
    assert "vercel_migrate.py" in build
    assert "alembic" not in build, "vercel.json must not call alembic directly"
