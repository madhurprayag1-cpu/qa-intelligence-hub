"""App start/stop hooks (backend/app/main.py) and Alembic's logging setup.

Startup must not run schema DDL in any environment (Alembic owns the schema),
the deprecated @app.on_event hooks are replaced by a lifespan, and shutdown
releases pooled database connections.
"""

import asyncio
import importlib
import os
import subprocess
import sys
from pathlib import Path

import pytest
from sqlalchemy import create_engine, inspect

ROOT = Path(__file__).resolve().parents[2]
app_module = importlib.import_module("app.main")


def _run_lifespan() -> None:
    async def cycle():
        async with app_module.app.router.lifespan_context(app_module.app):
            pass

    asyncio.run(cycle())


@pytest.mark.parametrize("deployed", [False, True], ids=["dev", "deployed"])
def test_startup_runs_no_schema_ddl_in_any_environment(monkeypatch, tmp_path, deployed):
    empty = create_engine(f"sqlite:///{tmp_path / 'empty.db'}")
    monkeypatch.setattr(app_module, "engine", empty)
    monkeypatch.setattr(app_module, "is_production_runtime", lambda: deployed)
    _run_lifespan()
    assert inspect(empty).get_table_names() == []
    empty.dispose()


def test_lifespan_replaces_deprecated_event_hooks():
    assert app_module.app.router.on_startup == []
    assert app_module.app.router.on_shutdown == []
    assert not hasattr(app_module, "ensure_additive_lifecycle_schema")


def test_shutdown_disposes_the_connection_pool(monkeypatch):
    calls = []

    class FakeEngine:
        def dispose(self):
            calls.append("dispose")

    monkeypatch.setattr(app_module, "engine", FakeEngine())
    _run_lifespan()
    assert calls == ["dispose"]


# Fresh interpreter: fileConfig replaces root handlers for the whole process.
_ALEMBIC_ENV_PROBE = """
import io, logging
from alembic.config import Config
from alembic.runtime.environment import EnvironmentContext
from alembic.script import ScriptDirectory

before = logging.getLogger("qahub.probe_before_migrations")
cfg = Config("alembic.ini")
script = ScriptDirectory.from_config(cfg)
# Offline mode with no revisions to run: env.py configures logging and Alembic
# but touches no database.
with EnvironmentContext(cfg, script, fn=lambda rev, ctx: [], as_sql=True,
                        destination_rev="head", output_buffer=io.StringIO()):
    script.run_env()
assert before.disabled is False, "env.py disabled loggers created before it ran"
"""


def test_alembic_env_keeps_existing_loggers_enabled():
    env = {k: v for k, v in os.environ.items() if not k.startswith("VERCEL")}
    env["PYTHONPATH"] = os.pathsep.join(str(ROOT / p) for p in ("backend", "qa-engine", "ai-engine"))
    result = subprocess.run(
        [sys.executable, "-c", _ALEMBIC_ENV_PROBE],
        cwd=ROOT / "backend",
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert result.returncode == 0, result.stderr
