#!/usr/bin/env python3
"""Read-only PostgreSQL health report: size vs plan limit, big tables, slow queries.

Gap review S6: nothing watched the database size against the hosting plan's
storage limit, and nothing reported slow queries. This script connects with a
read-only transaction, reads catalog/statistics views only, and prints:

* database size, and its share of a configurable plan limit;
* the largest tables (total size including indexes and TOAST) with their
  estimated row counts (``pg_stat_user_tables.n_live_tup``, no table scans);
* the slowest statements by mean execution time from ``pg_stat_statements``
  when that extension is installed and loaded, or a clear note when it is not.

Exit codes: 0 = OK or warning, 1 = size at or above ``--fail-percent`` of the
plan limit, 2 = cannot run (no URL, not PostgreSQL, connection or query error).

The URL comes from ``--database-url`` or ``DB_HEALTH_DATABASE_URL`` and is
never printed. Use a read-only role (docs/DB_MONITORING.md). Every query runs
in one ``BEGIN READ ONLY`` transaction with a statement timeout, then rolls back.

Usage::

    DB_HEALTH_DATABASE_URL=postgresql://... python scripts/db_health.py \\
        --plan-limit-mb 512 --warn-percent 70 --fail-percent 85 \\
        --markdown-out "$GITHUB_STEP_SUMMARY"
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass, field
from urllib.parse import urlsplit

EXIT_OK = 0
EXIT_OVER_LIMIT = 1
EXIT_ERROR = 2

# Neon Free plan storage per project is 0.5 GB (INFERENCE from Neon's public
# plan page; the owner must confirm the plan in use and set the real limit).
DEFAULT_PLAN_LIMIT_MB = 512
DEFAULT_WARN_PERCENT = 70.0
DEFAULT_FAIL_PERCENT = 85.0
DEFAULT_SLOW_QUERY_MS = 500.0
STATEMENT_TIMEOUT = "30s"
QUERY_TEXT_CHARS = 160

URL_ENV = "DB_HEALTH_DATABASE_URL"
_POSTGRES_SCHEMES = {"postgres", "postgresql"}

SIZE_SQL = (
    "SELECT current_database(), pg_database_size(current_database()), "
    "current_setting('server_version_num')::int"
)
TABLES_SQL = """
SELECT n.nspname || '.' || c.relname AS name,
       pg_total_relation_size(c.oid) AS total_bytes,
       s.n_live_tup AS estimated_rows
FROM pg_class c
JOIN pg_namespace n ON n.oid = c.relnamespace
LEFT JOIN pg_stat_user_tables s ON s.relid = c.oid
WHERE c.relkind IN ('r', 'p', 'm')
  AND n.nspname NOT IN ('pg_catalog', 'information_schema')
  AND n.nspname !~ '^pg_toast'
ORDER BY total_bytes DESC, name
LIMIT %s
"""
TABLE_COUNT_SQL = """
SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE c.relkind IN ('r', 'p', 'm')
  AND n.nspname NOT IN ('pg_catalog', 'information_schema')
  AND n.nspname !~ '^pg_toast'
"""
EXTENSION_SQL = "SELECT extversion FROM pg_extension WHERE extname = 'pg_stat_statements'"
# PostgreSQL 13 renamed mean_time/total_time to mean_exec_time/total_exec_time.
SLOW_SQL = """
SELECT calls, {mean} AS mean_ms, {total} AS total_ms, rows, query
FROM pg_stat_statements
WHERE dbid = (SELECT oid FROM pg_database WHERE datname = current_database())
  AND calls >= %s
ORDER BY mean_ms DESC
LIMIT %s
"""


class HealthError(RuntimeError):
    """The report cannot run; the message is safe to print (no URL, no password)."""


@dataclass
class TableStat:
    name: str
    total_bytes: int
    estimated_rows: int | None


@dataclass
class SlowQuery:
    calls: int
    mean_ms: float
    total_ms: float
    rows: int
    query: str


@dataclass
class Report:
    database: str
    database_bytes: int
    server_version_num: int
    table_count: int
    tables: list = field(default_factory=list)
    slow_queries_available: bool = False
    slow_queries_note: str = ""
    slow_queries: list = field(default_factory=list)


@dataclass
class Verdict:
    status: str  # "ok", "warning" or "over_limit"
    percent: float
    limit_bytes: int
    exit_code: int
    messages: list = field(default_factory=list)


def normalize_url(raw: str) -> str:
    """Return a libpq URL for psycopg; refuse anything that is not PostgreSQL."""
    raw = (raw or "").strip()
    if not raw:
        raise HealthError(f"no database URL: set {URL_ENV} or pass --database-url")
    scheme, sep, rest = raw.partition("://")
    if not sep:
        raise HealthError("the database URL is not a URL (expected postgresql://...)")
    base_scheme = scheme.split("+", 1)[0].lower()
    if base_scheme not in _POSTGRES_SCHEMES:
        raise HealthError(f"the database URL uses '{base_scheme}', not PostgreSQL")
    return f"postgresql://{rest}"


def _redact(message: str, url: str) -> str:
    """Remove the URL's user, password and host from a driver error message."""
    parts = urlsplit(url)
    for secret in (parts.password, parts.username, parts.hostname):
        if secret:
            message = message.replace(secret, "<redacted>")
    return message.replace(url, "<redacted>")


def _clean_query(text: str) -> str:
    text = re.sub(r"\s+", " ", text or "").strip()
    return text if len(text) <= QUERY_TEXT_CHARS else text[: QUERY_TEXT_CHARS - 3] + "..."


def collect_slow_queries(cursor, server_version_num: int, top: int, min_calls: int):
    """Return (available, note, [SlowQuery]); never raises for a missing/unloaded extension."""
    cursor.execute(EXTENSION_SQL)
    row = cursor.fetchone()
    if row is None:
        return False, (
            "pg_stat_statements is not installed in this database, so slow queries "
            "are not tracked. Run CREATE EXTENSION pg_stat_statements as the owner "
            "(docs/DB_MONITORING.md)."
        ), []
    mean, total = (
        ("mean_exec_time", "total_exec_time")
        if server_version_num >= 130000
        else ("mean_time", "total_time")
    )
    cursor.execute("SAVEPOINT db_health_slow")
    try:
        cursor.execute(SLOW_SQL.format(mean=mean, total=total), (min_calls, top))
        rows = cursor.fetchall()
    except Exception as exc:  # noqa: BLE001 - reported, the rest of the report still runs
        cursor.execute("ROLLBACK TO SAVEPOINT db_health_slow")
        sqlstate = getattr(exc, "sqlstate", None) or "unknown"
        detail = str(exc).splitlines()[0] if str(exc) else type(exc).__name__
        return False, (
            f"pg_stat_statements {row[0]} is installed but could not be read "
            f"(SQLSTATE {sqlstate}: {detail}). On a self-hosted server it must also be "
            "in shared_preload_libraries; see docs/DB_MONITORING.md."
        ), []
    cursor.execute("RELEASE SAVEPOINT db_health_slow")
    queries = [
        SlowQuery(int(c), round(float(m), 2), round(float(t), 2), int(r), _clean_query(q))
        for c, m, t, r, q in rows
    ]
    note = f"pg_stat_statements {row[0]}: top {len(queries)} statements by mean time (min {min_calls} calls)."
    return True, note, queries


def collect(conn, top_tables: int = 10, top_queries: int = 10, min_calls: int = 5) -> Report:
    """Read the report in one read-only transaction on ``conn`` (a DB-API connection)."""
    with conn.cursor() as cursor:
        cursor.execute(f"SET LOCAL statement_timeout = '{STATEMENT_TIMEOUT}'")
        cursor.execute(SIZE_SQL)
        database, size, version = cursor.fetchone()
        cursor.execute(TABLE_COUNT_SQL)
        table_count = int(cursor.fetchone()[0])
        cursor.execute(TABLES_SQL, (top_tables,))
        tables = [
            TableStat(name, int(total), None if rows is None else int(rows))
            for name, total, rows in cursor.fetchall()
        ]
        available, note, queries = collect_slow_queries(cursor, int(version), top_queries, min_calls)
    return Report(
        database=database,
        database_bytes=int(size),
        server_version_num=int(version),
        table_count=table_count,
        tables=tables,
        slow_queries_available=available,
        slow_queries_note=note,
        slow_queries=queries,
    )


def evaluate(
    report: Report,
    plan_limit_mb: float,
    warn_percent: float,
    fail_percent: float,
    slow_query_ms: float = DEFAULT_SLOW_QUERY_MS,
) -> Verdict:
    if plan_limit_mb <= 0:
        raise HealthError("--plan-limit-mb must be greater than 0")
    if not 0 < warn_percent <= fail_percent:
        raise HealthError("--warn-percent must be > 0 and <= --fail-percent")
    limit_bytes = int(plan_limit_mb * 1024 * 1024)
    exact = report.database_bytes * 100.0 / limit_bytes
    percent = round(exact, 1)  # display only; thresholds use the exact value
    messages = []
    if exact >= fail_percent:
        status, code = "over_limit", EXIT_OVER_LIMIT
        messages.append(
            f"Database uses {percent}% of the {format_bytes(limit_bytes)} plan limit "
            f"(fail threshold {fail_percent:g}%). Free space or upgrade the plan."
        )
    elif exact >= warn_percent:
        status, code = "warning", EXIT_OK
        messages.append(
            f"Database uses {percent}% of the {format_bytes(limit_bytes)} plan limit "
            f"(warn threshold {warn_percent:g}%)."
        )
    else:
        status, code = "ok", EXIT_OK
    slow = [q for q in report.slow_queries if q.mean_ms >= slow_query_ms]
    if slow:
        messages.append(f"{len(slow)} statement(s) average {slow_query_ms:g} ms or more.")
    if not report.slow_queries_available:
        messages.append("Slow-query tracking is unavailable (see Slow queries below).")
    return Verdict(status, percent, limit_bytes, code, messages)


def format_bytes(value: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if abs(value) < 1024 or unit == "GB":
            return f"{value:.0f} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024
    return f"{value:.1f} GB"  # pragma: no cover - loop always returns


def _rows(value):
    return "unknown" if value is None else f"{value:,}"


def render_text(report: Report, verdict: Verdict) -> str:
    lines = [
        f"DB health: {verdict.status.upper()} - {report.database} is "
        f"{format_bytes(report.database_bytes)} ({verdict.percent}% of "
        f"{format_bytes(verdict.limit_bytes)} plan limit)",
        *[f"  ! {m}" for m in verdict.messages],
        f"Largest tables (of {report.table_count}; rows are estimates):",
        *[
            f"  {t.name}: {format_bytes(t.total_bytes)}, ~{_rows(t.estimated_rows)} rows"
            for t in report.tables
        ],
        "Slow queries: " + report.slow_queries_note,
        *[
            f"  {q.mean_ms:.1f} ms mean x {q.calls} calls ({q.total_ms:.0f} ms total): {q.query}"
            for q in report.slow_queries
        ],
    ]
    return "\n".join(lines) + "\n"


def _md(text: str) -> str:
    return text.replace("|", "\\|").replace("`", "'")


def render_markdown(report: Report, verdict: Verdict) -> str:
    icon = {"ok": "OK", "warning": "WARNING", "over_limit": "OVER LIMIT"}[verdict.status]
    out = [
        f"## Database health: {icon}",
        "",
        f"- Database size: **{format_bytes(report.database_bytes)}** = "
        f"**{verdict.percent}%** of the {format_bytes(verdict.limit_bytes)} plan limit",
        *[f"- {_md(m)}" for m in verdict.messages],
        "",
        f"### Largest tables (of {report.table_count}; rows are estimates)",
        "",
        "| Table | Total size | Rows (est.) |",
        "| --- | ---: | ---: |",
        *[
            f"| {_md(t.name)} | {format_bytes(t.total_bytes)} | {_rows(t.estimated_rows)} |"
            for t in report.tables
        ],
        "",
        "### Slow queries",
        "",
        _md(report.slow_queries_note),
    ]
    if report.slow_queries:
        out += [
            "",
            "| Mean ms | Calls | Total ms | Query |",
            "| ---: | ---: | ---: | --- |",
            *[
                f"| {q.mean_ms:.1f} | {q.calls} | {q.total_ms:.0f} | `{_md(q.query)}` |"
                for q in report.slow_queries
            ],
        ]
    return "\n".join(out) + "\n"


def render_json(report: Report, verdict: Verdict) -> str:
    return json.dumps({"report": asdict(report), "verdict": asdict(verdict)}, indent=2) + "\n"


def connect_read_only(url: str):
    """Open a psycopg connection whose transactions are READ ONLY."""
    import psycopg

    conn = psycopg.connect(url, connect_timeout=10, autocommit=False)
    conn.read_only = True  # every transaction starts with BEGIN READ ONLY
    return conn


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--database-url", default=None, help=f"default: ${URL_ENV} (never printed)")
    parser.add_argument("--plan-limit-mb", type=float, default=DEFAULT_PLAN_LIMIT_MB)
    parser.add_argument("--warn-percent", type=float, default=DEFAULT_WARN_PERCENT)
    parser.add_argument("--fail-percent", type=float, default=DEFAULT_FAIL_PERCENT)
    parser.add_argument("--slow-query-ms", type=float, default=DEFAULT_SLOW_QUERY_MS)
    parser.add_argument("--top-tables", type=int, default=10)
    parser.add_argument("--top-queries", type=int, default=10)
    parser.add_argument("--min-calls", type=int, default=5)
    parser.add_argument("--format", choices=("text", "markdown", "json"), default="text")
    parser.add_argument("--markdown-out", default=None, help="also append the Markdown report here")
    return parser


def main(
    argv: Sequence[str] | None = None,
    env: Mapping[str, str] | None = None,
    connect: Callable[[str], object] | None = None,
) -> int:
    args = build_parser().parse_args(argv)
    env = os.environ if env is None else env
    connect = connect or connect_read_only
    raw = args.database_url if args.database_url is not None else env.get(URL_ENV, "")
    try:
        url = normalize_url(raw)
        try:
            conn = connect(url)
        except Exception as exc:  # noqa: BLE001 - message redacted below
            raise HealthError(
                f"could not connect ({type(exc).__name__}): {_redact(str(exc), url)}"
            ) from None
        try:
            report = collect(conn, args.top_tables, args.top_queries, args.min_calls)
        except Exception as exc:  # noqa: BLE001
            raise HealthError(
                f"query failed ({type(exc).__name__}): {_redact(str(exc), url)}"
            ) from None
        finally:
            try:
                conn.rollback()
            finally:
                conn.close()
        verdict = evaluate(
            report, args.plan_limit_mb, args.warn_percent, args.fail_percent, args.slow_query_ms
        )
    except HealthError as exc:
        print(f"DB health: ERROR - {exc}", file=sys.stderr)
        return EXIT_ERROR

    render = {"text": render_text, "markdown": render_markdown, "json": render_json}[args.format]
    sys.stdout.write(render(report, verdict))
    if args.markdown_out:
        with open(args.markdown_out, "a", encoding="utf-8") as handle:
            handle.write(render_markdown(report, verdict))
    return verdict.exit_code


if __name__ == "__main__":
    sys.exit(main())
