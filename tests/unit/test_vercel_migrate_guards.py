"""Production migration guards in backend/vercel_migrate.py (hermetic: SQLite + fakes).

``--apply`` and ``--check`` must fail closed without a PostgreSQL DATABASE_URL,
must never move the schema backwards or onto a fork, and must log what they
do; ``--check`` must change nothing.
The PostgreSQL-only behaviour (advisory lock, timeouts) is exercised against a
real server in tests/database/test_vercel_migrate_postgres.py.
"""

from types import SimpleNamespace

import pytest
import vercel_migrate
from alembic import command
from app.core.config import settings
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import OperationalError
from vercel_migrate import (
    LOCK_TIMEOUT,
    MIGRATION_LOCK_KEY,
    STATEMENT_TIMEOUT,
    MigrationRefused,
    check_upgrade_path,
    check_with_guards,
    load_script_directory,
    main,
    resolve_database_url,
    upgrade_with_guards,
)

CONFIG, SCRIPT = load_script_directory()
HEAD = SCRIPT.get_current_head()
PREVIOUS = SCRIPT.get_revision(HEAD).down_revision
BASE = SCRIPT.get_base()


APPLY = ["--apply"]
CHECK = ["--check"]


def _prod(**extra):
    return {"VERCEL_ENV": "production", **extra}


def _never(_url):
    pytest.fail("must not run")


# --- fail closed on the database URL -------------------------------------------------


@pytest.mark.parametrize(
    "env",
    [_prod(), _prod(DATABASE_URL=""), _prod(DATABASE_URL="   ")],
    ids=["unset", "empty", "blank"],
)
def test_production_without_database_url_fails_closed(env, capsys):
    calls = []
    assert main(env, calls.append, APPLY) == 1
    assert calls == []
    err = capsys.readouterr().err
    assert "Refusing to migrate the production database" in err
    assert "DATABASE_URL is not set" in err


@pytest.mark.parametrize(
    "url, backend",
    [
        ("sqlite:///./qa_intelligence.db", "sqlite"),
        ("sqlite://", "sqlite"),
        ("mysql://u:p@h/db", "mysql"),
    ],
)
def test_production_refuses_non_postgres_urls(url, backend, capsys):
    calls = []
    assert main(_prod(DATABASE_URL=url), calls.append, APPLY) == 1
    assert calls == []
    assert f"points at '{backend}', not PostgreSQL" in capsys.readouterr().err


def test_invalid_url_is_refused_without_echoing_it(capsys):
    calls = []
    assert main(_prod(DATABASE_URL="not a url s3cr3t"), calls.append, APPLY) == 1
    assert calls == []
    err = capsys.readouterr().err
    assert "not a valid database URL" in err
    assert "s3cr3t" not in err


@pytest.mark.parametrize(
    "raw",
    ["postgres://u:pw@h:5432/db", "postgresql://u:pw@h:5432/db", "postgresql+psycopg://u:pw@h:5432/db"],
)
def test_postgres_urls_are_normalised_like_the_app(raw):
    assert resolve_database_url({"DATABASE_URL": f"  {raw}  "}) == "postgresql+psycopg://u:pw@h:5432/db"


@pytest.mark.parametrize("argv", [APPLY, CHECK], ids=["apply", "check"])
def test_database_password_is_never_logged(argv, capsys):
    url = "postgresql://u:hunter2@h/db"
    assert main(_prod(DATABASE_URL=url), lambda _url: None, argv, check=lambda _url: None) == 0
    out = capsys.readouterr()
    assert "hunter2" not in out.out + out.err


def test_preview_apply_does_not_need_a_database_url():
    assert main({"VERCEL_ENV": "preview"}, _never, APPLY) == 0


@pytest.mark.parametrize(
    "env",
    [{}, {"DATABASE_URL": "   "}, {"DATABASE_URL": "sqlite:///./qa_intelligence.db"}],
    ids=["unset", "blank", "sqlite"],
)
def test_check_fails_closed_without_a_postgres_url(env, capsys):
    assert main(env, _never, CHECK, check=_never) == 1
    assert "Refusing to check the production database" in capsys.readouterr().err


def test_check_reports_refusal_from_the_check(capsys):
    def refuse(_url):
        raise MigrationRefused("the database is at revision deadbeef0000")

    assert main({"DATABASE_URL": "postgresql://u:p@h/db"}, _never, CHECK, check=refuse) == 1
    assert "Refusing to check the production database: the database is at revision deadbeef0000" in (
        capsys.readouterr().err
    )


# --- forward-only upgrade path ---------------------------------------------------------


@pytest.mark.parametrize("current", [(), (BASE,), (PREVIOUS,), (HEAD,)], ids=["empty", "base", "previous", "head"])
def test_upgrade_path_allows_ancestors_of_head(current):
    assert check_upgrade_path(SCRIPT, current) == HEAD


def test_upgrade_path_refuses_unknown_revision():
    with pytest.raises(MigrationRefused, match="deadbeef0000, which is not an ancestor"):
        check_upgrade_path(SCRIPT, ("deadbeef0000",))


def test_upgrade_path_refuses_if_any_current_head_is_unknown():
    with pytest.raises(MigrationRefused, match="deadbeef0000"):
        check_upgrade_path(SCRIPT, (PREVIOUS, "deadbeef0000"))


class _FakeScript:
    def __init__(self, heads, lineage=()):
        self._heads = heads
        self._lineage = lineage

    def get_heads(self):
        return list(self._heads)

    def walk_revisions(self, base, head):
        return [SimpleNamespace(revision=r) for r in self._lineage]


@pytest.mark.parametrize("heads", [[], ["a1", "b2"]], ids=["no-head", "two-heads"])
def test_upgrade_path_requires_exactly_one_head(heads):
    with pytest.raises(MigrationRefused, match=f"{len(heads)} Alembic heads"):
        check_upgrade_path(_FakeScript(heads), ())


def test_upgrade_path_refuses_sibling_branch():
    # target "c" descends from "a"; the database sits on sibling branch "b".
    script = _FakeScript(["c"], lineage=["c", "a"])
    with pytest.raises(MigrationRefused, match="revision b, which is not an ancestor of this build's head c"):
        check_upgrade_path(script, ("b",))


# --- lock and timeouts (fake connection) ---------------------------------------------


class _FakeConnection:
    def __init__(self, fail_lock_with=None):
        self.executed = []
        self.fail_lock_with = fail_lock_with

    def execute(self, statement, params=None):
        sql = str(statement)
        self.executed.append((sql, params))
        if "pg_advisory_xact_lock" in sql and self.fail_lock_with:
            raise OperationalError(sql, params, self.fail_lock_with)


def test_lock_is_transaction_scoped_and_waits_with_its_own_timeout():
    conn = _FakeConnection()
    vercel_migrate._acquire_lock(conn, "42s")
    assert conn.executed == [
        ("SELECT set_config(:name, :value, true)", {"name": "lock_timeout", "value": "42s"}),
        ("SELECT set_config(:name, :value, true)", {"name": "statement_timeout", "value": "0"}),
        ("SELECT pg_advisory_xact_lock(:key)", {"key": MIGRATION_LOCK_KEY}),
    ]


def test_lock_wait_timeout_becomes_a_clear_refusal():
    conn = _FakeConnection(fail_lock_with=SimpleNamespace(sqlstate="55P03"))
    with pytest.raises(MigrationRefused, match="another deploy held the migration lock for longer than 1s"):
        vercel_migrate._acquire_lock(conn, "1s")


def test_other_lock_errors_propagate():
    conn = _FakeConnection(fail_lock_with=SimpleNamespace(sqlstate="08006"))
    with pytest.raises(OperationalError):
        vercel_migrate._acquire_lock(conn, "1s")


def test_default_timeouts_are_bounded():
    assert LOCK_TIMEOUT == "10s"
    assert STATEMENT_TIMEOUT == "300s"
    assert 0 < MIGRATION_LOCK_KEY < 2**63


# --- real upgrades on SQLite -----------------------------------------------------------


def _revisions(url):
    engine = create_engine(url)
    try:
        with engine.connect() as conn:
            if not inspect(conn).has_table("alembic_version"):
                return []
            return [r[0] for r in conn.execute(text("SELECT version_num FROM alembic_version"))]
    finally:
        engine.dispose()


@pytest.fixture()
def sqlite_url(tmp_path):
    return f"sqlite:///{tmp_path / 'migrate.db'}"


def test_upgrade_from_empty_then_rerun_is_a_noop(sqlite_url):
    logs = []
    assert upgrade_with_guards(sqlite_url, log=logs.append) == HEAD
    assert _revisions(sqlite_url) == [HEAD]
    assert f"[QAH] Database revision: <empty database> -> {HEAD}" in logs

    logs.clear()
    assert upgrade_with_guards(sqlite_url, log=logs.append) == HEAD
    assert f"[QAH] Database revision: {HEAD} -> {HEAD}" in logs
    assert any("nothing to apply" in line for line in logs)


def test_upgrade_from_previous_release(sqlite_url, monkeypatch):
    monkeypatch.setattr(settings, "database_url", sqlite_url)  # env.py reads settings
    command.upgrade(CONFIG, PREVIOUS)
    assert _revisions(sqlite_url) == [PREVIOUS]

    logs = []
    assert upgrade_with_guards(sqlite_url, log=logs.append) == HEAD
    assert f"[QAH] Database revision: {PREVIOUS} -> {HEAD}" in logs
    assert _revisions(sqlite_url) == [HEAD]


def test_unknown_database_revision_is_refused_and_left_untouched(sqlite_url):
    engine = create_engine(sqlite_url)
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE alembic_version (version_num VARCHAR(32) NOT NULL PRIMARY KEY)"))
        conn.execute(text("INSERT INTO alembic_version VALUES ('deadbeef0000')"))
    engine.dispose()

    with pytest.raises(MigrationRefused, match="deadbeef0000"):
        upgrade_with_guards(sqlite_url, log=lambda _line: None)

    assert _revisions(sqlite_url) == ["deadbeef0000"]
    engine = create_engine(sqlite_url)
    with engine.connect() as conn:
        assert inspect(conn).get_table_names() == ["alembic_version"]
    engine.dispose()


def test_main_reports_refusal_from_the_upgrade(monkeypatch, capsys):
    def refuse(_url):
        raise MigrationRefused("the database is at revision deadbeef0000")

    assert main(_prod(DATABASE_URL="postgresql://u:p@h/db"), refuse, APPLY) == 1
    assert "Refusing to migrate the production database: the database is at revision deadbeef0000" in (
        capsys.readouterr().err
    )


# --- --check on SQLite: reports, changes nothing ---------------------------------------


def _table_names(url):
    engine = create_engine(url)
    try:
        with engine.connect() as conn:
            return sorted(inspect(conn).get_table_names())
    finally:
        engine.dispose()


def test_check_on_empty_database_reports_and_creates_nothing(sqlite_url):
    logs = []
    assert check_with_guards(sqlite_url, log=logs.append) == ((), HEAD)
    assert logs == [f"[QAH] Database revision: <empty database> -> {HEAD}"]
    assert _table_names(sqlite_url) == []


def test_check_reports_pending_revision_and_changes_nothing(sqlite_url, monkeypatch):
    monkeypatch.setattr(settings, "database_url", sqlite_url)  # env.py reads settings
    command.upgrade(CONFIG, PREVIOUS)
    tables = _table_names(sqlite_url)

    logs = []
    assert check_with_guards(sqlite_url, log=logs.append) == ((PREVIOUS,), HEAD)
    assert logs == [f"[QAH] Database revision: {PREVIOUS} -> {HEAD}"]
    assert _revisions(sqlite_url) == [PREVIOUS]
    assert _table_names(sqlite_url) == tables


def test_check_at_head_says_up_to_date(sqlite_url):
    upgrade_with_guards(sqlite_url, log=lambda _line: None)
    logs = []
    assert check_with_guards(sqlite_url, log=logs.append) == ((HEAD,), HEAD)
    assert logs == [f"[QAH] Database revision: {HEAD} (up to date)"]


def test_check_refuses_unknown_revision_and_changes_nothing(sqlite_url):
    engine = create_engine(sqlite_url)
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE alembic_version (version_num VARCHAR(32) NOT NULL PRIMARY KEY)"))
        conn.execute(text("INSERT INTO alembic_version VALUES ('deadbeef0000')"))
    engine.dispose()

    with pytest.raises(MigrationRefused, match="deadbeef0000, which is not an ancestor"):
        check_with_guards(sqlite_url, log=lambda _line: None)
    assert _revisions(sqlite_url) == ["deadbeef0000"]
    assert _table_names(sqlite_url) == ["alembic_version"]
