"""scripts/db_health.py: read-only DB size / table / slow-query report (gap review S6).

Most tests use a fake DB-API connection, so they run everywhere. The last
tests run the real queries against the suite's PostgreSQL database (the CI
backend job); they are only defined when the suite runs on PostgreSQL, and a
guard test makes sure that is the case in CI.
"""

import importlib.util
import json
import os
import sys
from pathlib import Path

import pytest
from sqlalchemy.engine import make_url

from app.core.config import settings

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "db_health.py"
_spec = importlib.util.spec_from_file_location("db_health", SCRIPT)
db_health = importlib.util.module_from_spec(_spec)
sys.modules["db_health"] = db_health  # dataclasses resolve annotations through sys.modules
_spec.loader.exec_module(db_health)

MB = 1024 * 1024


class FakeCursor:
    """Answers the script's queries from canned results, keyed by a SQL fragment."""

    def __init__(self, conn):
        self.conn = conn
        self._result = []

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, sql, params=None):
        self.conn.executed.append((sql, params))
        for fragment, result in self.conn.answers:
            if fragment in sql:
                if isinstance(result, Exception):
                    raise result
                self._result = list(result)
                return
        self._result = []

    def fetchone(self):
        return self._result[0] if self._result else None

    def fetchall(self):
        return self._result


class FakeConnection:
    def __init__(self, answers):
        self.answers = answers
        self.executed = []
        self.rolled_back = False
        self.closed = False

    def cursor(self):
        return FakeCursor(self)

    def rollback(self):
        self.rolled_back = True

    def close(self):
        self.closed = True


class FakeSqlError(Exception):
    sqlstate = "55000"


def _answers(size_bytes=100 * MB, version=160004, extension=None, slow=None):
    answers = [
        ("pg_database_size", [("qa_intelligence", size_bytes, version)]),
        ("SELECT count(*) FROM pg_class", [(2,)]),
        ("pg_total_relation_size", [("public.flights", 60 * MB, 42021), ("public.bookings", 8 * MB, None)]),
        ("FROM pg_extension", [] if extension is None else [(extension,)]),
    ]
    if slow is not None:
        answers.append(("FROM pg_stat_statements", slow))
    return answers


def _sql_run(conn, fragment):
    return [sql for sql, _ in conn.executed if fragment in sql]


# --- URL handling ------------------------------------------------------------


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("postgres://u:p@h/db", "postgresql://u:p@h/db"),
        ("postgresql://u:p@h/db?sslmode=require", "postgresql://u:p@h/db?sslmode=require"),
        ("postgresql+psycopg://u:p@h/db", "postgresql://u:p@h/db"),
        ("  postgresql://h/db \n", "postgresql://h/db"),
    ],
)
def test_normalize_url_accepts_postgres_forms(raw, expected):
    assert db_health.normalize_url(raw) == expected


@pytest.mark.parametrize(
    "raw, message",
    [
        ("", "no database URL"),
        ("   ", "no database URL"),
        ("sqlite:///./qa.db", "not PostgreSQL"),
        ("mysql://u:p@h/db", "not PostgreSQL"),
        ("just-a-host", "not a URL"),
    ],
)
def test_normalize_url_refuses_everything_else(raw, message):
    with pytest.raises(db_health.HealthError, match=message):
        db_health.normalize_url(raw)


def test_redact_removes_credentials_and_host():
    url = "postgresql://reader:s3cr3t@ep-x.neon.tech/db"
    msg = 'connection to server at "ep-x.neon.tech" failed for user "reader" (password s3cr3t)'
    redacted = db_health._redact(msg, url)
    assert "s3cr3t" not in redacted and "reader" not in redacted and "ep-x.neon.tech" not in redacted


# --- collection --------------------------------------------------------------


def test_collect_reads_size_tables_and_reports_missing_extension():
    conn = FakeConnection(_answers())
    report = db_health.collect(conn, top_tables=5)
    assert report.database == "qa_intelligence"
    assert report.database_bytes == 100 * MB
    assert report.table_count == 2
    assert [t.name for t in report.tables] == ["public.flights", "public.bookings"]
    assert report.tables[1].estimated_rows is None
    assert report.slow_queries_available is False
    assert "not installed" in report.slow_queries_note
    assert _sql_run(conn, "FROM pg_stat_statements") == []
    # Bounded: every query runs under a statement timeout set first.
    assert "statement_timeout" in conn.executed[0][0]
    assert any("pg_total_relation_size" in sql and params == (5,) for sql, params in conn.executed)


def test_collect_uses_exec_time_columns_on_postgres_13_and_later():
    slow = [(12, 850.456, 10205.5, 12, "SELECT *\n  FROM flights   WHERE origin_id = $1")]
    conn = FakeConnection(_answers(extension="1.10", slow=slow))
    report = db_health.collect(conn, top_queries=3, min_calls=2)
    assert report.slow_queries_available is True
    (query,) = report.slow_queries
    assert query.mean_ms == 850.46 and query.calls == 12
    assert query.query == "SELECT * FROM flights WHERE origin_id = $1"
    (sql,) = _sql_run(conn, "FROM pg_stat_statements")
    assert "mean_exec_time" in sql
    assert (sql, (2, 3)) in conn.executed


def test_collect_uses_legacy_columns_before_postgres_13():
    conn = FakeConnection(_answers(version=120015, extension="1.7", slow=[]))
    report = db_health.collect(conn)
    (sql,) = _sql_run(conn, "FROM pg_stat_statements")
    assert "mean_time" in sql and "mean_exec_time" not in sql
    assert report.slow_queries_available is True and report.slow_queries == []


def test_collect_survives_extension_that_is_not_preloaded():
    error = FakeSqlError("pg_stat_statements must be loaded via shared_preload_libraries")
    conn = FakeConnection(_answers(extension="1.10", slow=error))
    report = db_health.collect(conn)
    assert report.slow_queries_available is False
    assert "SQLSTATE 55000" in report.slow_queries_note
    assert "shared_preload_libraries" in report.slow_queries_note
    # The failed read is undone with a savepoint so the transaction stays usable.
    assert _sql_run(conn, "ROLLBACK TO SAVEPOINT db_health_slow")


def test_long_query_text_is_truncated():
    long_query = "SELECT " + ", ".join(f"col_{i}" for i in range(100)) + " FROM t"
    conn = FakeConnection(_answers(extension="1.10", slow=[(5, 1.0, 5.0, 5, long_query)]))
    (query,) = db_health.collect(conn).slow_queries
    assert len(query.query) == db_health.QUERY_TEXT_CHARS and query.query.endswith("...")


# --- thresholds --------------------------------------------------------------


def _report(size_bytes, slow=()):
    return db_health.Report(
        database="db",
        database_bytes=size_bytes,
        server_version_num=160004,
        table_count=0,
        slow_queries_available=True,
        slow_queries_note="ok",
        slow_queries=list(slow),
    )


@pytest.mark.parametrize(
    "size_mb, status, code",
    [
        (100, "ok", 0),
        (358, "ok", 0),
        (359, "warning", 0),
        (435, "warning", 0),
        (436, "over_limit", 1),
        (600, "over_limit", 1),
    ],
)
def test_evaluate_against_plan_limit(size_mb, status, code):
    verdict = db_health.evaluate(_report(size_mb * MB), plan_limit_mb=512, warn_percent=70, fail_percent=85)
    assert (verdict.status, verdict.exit_code) == (status, code)


def test_evaluate_flags_slow_statements_without_failing():
    slow = [db_health.SlowQuery(10, 900.0, 9000.0, 10, "q1"), db_health.SlowQuery(10, 20.0, 200.0, 10, "q2")]
    verdict = db_health.evaluate(_report(MB, slow), 512, 70, 85, slow_query_ms=500)
    assert verdict.exit_code == 0
    assert any("1 statement(s) average 500 ms" in m for m in verdict.messages)


@pytest.mark.parametrize("limit, warn, fail", [(0, 70, 85), (-1, 70, 85), (512, 90, 80), (512, 0, 85)])
def test_evaluate_rejects_bad_thresholds(limit, warn, fail):
    with pytest.raises(db_health.HealthError):
        db_health.evaluate(_report(MB), limit, warn, fail)


# --- main --------------------------------------------------------------------


def _run(capsys, argv, answers=None, env=None, connect=None):
    conn = FakeConnection(answers or _answers())
    code = db_health.main(
        argv,
        env=env if env is not None else {"DB_HEALTH_DATABASE_URL": "postgresql://r:pw@h/db"},
        connect=connect or (lambda url: conn),
    )
    out, err = capsys.readouterr()
    return code, out, err, conn


def test_main_ok_prints_report_and_closes_read_only_connection(capsys):
    code, out, err, conn = _run(capsys, [])
    assert code == 0 and err == ""
    assert "DB health: OK" in out and "public.flights: 60.0 MB" in out
    assert "pw" not in out and "postgresql://" not in out
    assert conn.rolled_back and conn.closed


def test_main_exits_1_above_fail_threshold(capsys):
    code, out, _, _ = _run(capsys, ["--plan-limit-mb", "100", "--fail-percent", "90"])
    assert code == 1 and "OVER_LIMIT" in out


def test_main_exits_2_without_url(capsys):
    code, _, err, _ = _run(capsys, [], env={})
    assert code == 2 and "DB_HEALTH_DATABASE_URL" in err


def test_main_exits_2_on_connection_error_without_leaking_secrets(capsys):
    def refuse(url):
        raise OSError(f"cannot reach {url} as r with password pw at h")

    code, out, err, _ = _run(capsys, [], env={"DB_HEALTH_DATABASE_URL": "postgresql://r:pw@h/db"}, connect=refuse)
    assert code == 2 and out == ""
    assert "could not connect (OSError)" in err
    assert "pw" not in err and "postgresql://" not in err


def test_main_exits_2_when_a_query_fails_and_still_closes(capsys):
    answers = [("pg_database_size", RuntimeError("permission denied"))]
    code, _, err, conn = _run(capsys, [], answers=answers)
    assert code == 2 and "query failed (RuntimeError)" in err
    assert conn.closed


def test_database_url_flag_overrides_env(capsys):
    seen = []
    conn = FakeConnection(_answers())
    db_health.main(
        ["--database-url", "postgres://flag/db"],
        env={"DB_HEALTH_DATABASE_URL": "postgresql://env/db"},
        connect=lambda url: seen.append(url) or conn,
    )
    capsys.readouterr()
    assert seen == ["postgresql://flag/db"]


def test_markdown_and_json_outputs(capsys, tmp_path):
    summary = tmp_path / "summary.md"
    summary.write_text("existing\n")
    slow = [(9, 700.0, 6300.0, 9, "SELECT a | b FROM t")]
    code, out, _, _ = _run(
        capsys, ["--format", "json", "--markdown-out", str(summary)], answers=_answers(extension="1.10", slow=slow)
    )
    assert code == 0
    data = json.loads(out)
    assert data["verdict"]["status"] == "ok"
    assert data["report"]["tables"][0]["name"] == "public.flights"
    markdown = summary.read_text()
    assert markdown.startswith("existing\n## Database health: OK")
    assert "| public.flights | 60.0 MB | 42,021 |" in markdown
    assert "SELECT a \\| b FROM t" in markdown  # pipes escaped inside the table


def test_format_bytes():
    assert db_health.format_bytes(512) == "512 B"
    assert db_health.format_bytes(1536) == "1.5 KB"
    assert db_health.format_bytes(512 * MB) == "512.0 MB"
    assert db_health.format_bytes(3 * 1024 * MB) == "3.0 GB"


# --- real PostgreSQL (CI backend job) ----------------------------------------

_ON_POSTGRES = make_url(settings.database_url).get_backend_name() == "postgresql"


def test_real_database_tests_are_defined_in_ci():
    defined = "test_report_runs_read_only_on_real_postgres" in globals()
    assert defined == _ON_POSTGRES
    if os.environ.get("CI") == "true" and _ON_POSTGRES:
        assert defined


if _ON_POSTGRES:

    def _real_url():
        return db_health.normalize_url(settings.database_url)

    def test_report_runs_read_only_on_real_postgres():
        conn = db_health.connect_read_only(_real_url())
        try:
            report = db_health.collect(conn)
            assert report.database_bytes > 0 and report.table_count > 0
            assert any(t.name.endswith(".flights") for t in report.tables)
            assert report.slow_queries_note  # installed, unloaded or missing: always explained
            with conn.cursor() as cursor:
                cursor.execute("SHOW transaction_read_only")
                assert cursor.fetchone()[0] == "on"
        finally:
            conn.rollback()
            conn.close()

    def test_read_only_connection_refuses_writes():
        import psycopg

        conn = db_health.connect_read_only(_real_url())
        try:
            with conn.cursor() as cursor, pytest.raises(psycopg.errors.ReadOnlySqlTransaction):
                cursor.execute("CREATE TABLE db_health_must_not_exist (id int)")
        finally:
            conn.rollback()
            conn.close()

    def test_main_against_real_postgres_exits_0(capsys):
        code = db_health.main(["--plan-limit-mb", "100000"], env={"DB_HEALTH_DATABASE_URL": settings.database_url})
        out, err = capsys.readouterr()
        assert code == 0, err
        assert "DB health: OK" in out
