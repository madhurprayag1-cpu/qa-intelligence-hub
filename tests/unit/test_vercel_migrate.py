"""CLI and production gate of backend/vercel_migrate.py.

A merge to main must not migrate the production database: the script does
nothing unless asked. ``--apply`` migrates (production only); ``--check`` only
reports. The guards themselves are covered in test_vercel_migrate_guards.py.
"""

import subprocess
import sys

import pytest
import sqlalchemy
import vercel_migrate
from vercel_migrate import BACKEND_DIR, SKIPPED_MESSAGE, main, should_run_migrations

PROD_URL = "postgresql://user:secret@db.example.com/app"
NORMALISED = "postgresql+psycopg://user:secret@db.example.com/app"


class _Recorder:
    def __init__(self):
        self.calls = []

    def __call__(self, url):
        self.calls.append(url)


def _never(_url):
    pytest.fail("must not connect")


# --- no flag: never connects ------------------------------------------------------------


@pytest.mark.parametrize("argv", [None, []], ids=["argv-none", "argv-empty"])
def test_no_flag_does_nothing_and_never_connects(argv, monkeypatch, capsys):
    def no_engine(*_a, **_k):
        pytest.fail("must not create a database engine")

    monkeypatch.setattr(sqlalchemy, "create_engine", no_engine)
    env = {"VERCEL_ENV": "production", "DATABASE_URL": PROD_URL}
    assert main(env, _never, argv, check=_never) == 0
    assert capsys.readouterr().out == SKIPPED_MESSAGE + "\n"


def test_skipped_message_is_the_documented_string():
    assert SKIPPED_MESSAGE == "[QAH] migrations skipped: run with --apply"


def test_script_without_a_flag_exits_0_without_connecting():
    """As a process: a URL that cannot be reached proves nothing connected."""
    proc = subprocess.run(
        [sys.executable, "vercel_migrate.py"],
        cwd=BACKEND_DIR,
        env={"VERCEL_ENV": "production", "DATABASE_URL": "postgresql://u:p@127.0.0.1:1/none", "PATH": ""},
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout == SKIPPED_MESSAGE + "\n"
    assert proc.stderr == ""


def test_apply_and_check_are_mutually_exclusive(capsys):
    with pytest.raises(SystemExit) as excinfo:
        main({}, _never, ["--apply", "--check"], check=_never)
    assert excinfo.value.code == 2
    assert "not allowed with argument" in capsys.readouterr().err


def test_unknown_flag_is_rejected():
    with pytest.raises(SystemExit) as excinfo:
        main({}, _never, ["--force"], check=_never)
    assert excinfo.value.code == 2


# --- --apply ----------------------------------------------------------------------------


@pytest.mark.parametrize("value", ["production", "PRODUCTION", " production "])
def test_apply_on_production_runs_migrations(value, capsys):
    run = _Recorder()
    assert main({"VERCEL_ENV": value, "DATABASE_URL": PROD_URL}, run, ["--apply"], check=_never) == 0
    assert run.calls == [NORMALISED]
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
def test_apply_outside_production_skips_and_logs(env, capsys):
    run = _Recorder()
    assert main(env, run, ["--apply"], check=_never) == 0
    assert run.calls == []
    out = capsys.readouterr().out
    assert "Skipping database migrations" in out
    expected = env.get("VERCEL_ENV", "").strip() or "<unset>"
    assert f"VERCEL_ENV={expected}" in out


def test_apply_migration_failure_fails():
    def failing(_url):
        raise RuntimeError("migration exploded")

    with pytest.raises(RuntimeError, match="migration exploded"):
        main({"VERCEL_ENV": "production", "DATABASE_URL": PROD_URL}, failing, ["--apply"])


def test_should_run_migrations_only_for_production():
    assert should_run_migrations({"VERCEL_ENV": "production"}) is True
    assert should_run_migrations({"VERCEL_ENV": "preview"}) is False
    assert should_run_migrations({}) is False


def test_main_reads_process_environment(monkeypatch):
    monkeypatch.setenv("VERCEL_ENV", "preview")
    run = _Recorder()
    assert vercel_migrate.main(migrate=run, argv=["--apply"]) == 0
    assert run.calls == []


# --- --check ----------------------------------------------------------------------------


@pytest.mark.parametrize("vercel_env", ["production", "preview", None], ids=["production", "preview", "unset"])
def test_check_never_migrates(vercel_env, capsys):
    env = {"DATABASE_URL": PROD_URL}
    if vercel_env is not None:
        env["VERCEL_ENV"] = vercel_env
    checked = _Recorder()
    assert main(env, _never, ["--check"], check=checked) == 0
    assert checked.calls == [NORMALISED]
    assert "read-only" in capsys.readouterr().out


def test_check_failure_fails():
    def failing(_url):
        raise RuntimeError("cannot connect")

    with pytest.raises(RuntimeError, match="cannot connect"):
        main({"DATABASE_URL": PROD_URL}, _never, ["--check"], check=failing)
