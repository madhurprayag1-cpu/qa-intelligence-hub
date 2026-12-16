#!/usr/bin/env python3
"""Delete old telemetry rows: quality gate runs, production observations, resolved incidents.

Roadmap P2-16: these tables only ever grow. This script counts, and with
``--apply`` deletes, rows older than a number of days per table:

* ``quality_gate_runs``: runs created before the cutoff;
* ``production_observations``: observations created before the cutoff;
* ``production_incidents``: RESOLVED incidents resolved (or, with no
  resolved_at, created) before the cutoff. Open incidents are never deleted.

Not covered on purpose:

* ``rag_document_chunks``: ``created_at`` is the first ingest time and a
  re-ingest updates the row in place, so an old row can be a chunk that is
  still in use. Age says nothing about whether it is safe to delete.
* domain records (bookings, payments, orders, transactions, call records,
  clinical observations): business data, not telemetry.

Safety:

* dry run by default: it only counts and prints. Nothing is deleted without
  ``--apply``;
* ``--apply`` on a server other than localhost also needs ``--confirm-host``
  with that exact host name, so a copied command can't hit production by
  mistake;
* all deletes run in one transaction (PostgreSQL: with a statement timeout):
  either every table is pruned or none is;
* nothing schedules it. Run it by hand, dry run first.

The URL comes from ``--database-url``, else ``RETENTION_DATABASE_URL``, else
``DATABASE_URL``. It is never printed.

Usage::

    python scripts/retention.py                       # dry run, default ages
    python scripts/retention.py --gate-runs-days 30   # dry run, custom age
    python scripts/retention.py --apply --confirm-host db.example.com

Exit codes: 0 = done (dry run or applied), 2 = cannot run (bad arguments, no
URL, connection or query error).
"""
from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import Connection, make_url
from sqlalchemy.exc import ArgumentError, SQLAlchemyError

EXIT_OK = 0
EXIT_ERROR = 2

URL_ENVS = ("RETENTION_DATABASE_URL", "DATABASE_URL")
LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}
MIN_DAYS = 7
STATEMENT_TIMEOUT = "120s"


@dataclass(frozen=True)
class Target:
    option: str  # argparse dest, e.g. gate_runs_days
    table: str
    where: str  # SQL condition, :cutoff is the bound parameter
    default_days: int
    description: str


TARGETS: tuple[Target, ...] = (
    Target(
        option="gate_runs_days",
        table="quality_gate_runs",
        where="created_at < :cutoff",
        default_days=180,
        description="quality gate runs",
    ),
    Target(
        option="observations_days",
        table="production_observations",
        where="created_at < :cutoff",
        default_days=90,
        description="production observations",
    ),
    Target(
        option="incidents_days",
        table="production_incidents",
        where="status = 'RESOLVED' AND COALESCE(resolved_at, created_at) < :cutoff",
        default_days=365,
        description="resolved production incidents",
    ),
)


@dataclass
class Result:
    table: str
    description: str
    days: int
    cutoff: datetime
    matching: int | None  # None: the table does not exist
    deleted: int = 0


def _positive_days(value: str) -> int:
    days = int(value)
    if days < MIN_DAYS:
        raise argparse.ArgumentTypeError(f"must be at least {MIN_DAYS} days, got {days}")
    return days


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Count, and with --apply delete, old telemetry rows.")
    parser.add_argument("--database-url", help="defaults to RETENTION_DATABASE_URL, then DATABASE_URL")
    for target in TARGETS:
        parser.add_argument(
            "--" + target.option.replace("_", "-"),
            dest=target.option,
            type=_positive_days,
            default=target.default_days,
            help=f"keep {target.description} younger than this many days (default {target.default_days})",
        )
    parser.add_argument("--apply", action="store_true", help="delete the rows (default: dry run, count only)")
    parser.add_argument(
        "--confirm-host",
        help="with --apply on a non-local server: the database host name, typed out as a confirmation",
    )
    parser.add_argument("--now", help=argparse.SUPPRESS)  # ISO time, for tests only
    return parser


def resolve_url(cli_url: str | None, environ: dict[str, str]) -> str | None:
    if cli_url:
        return cli_url
    for name in URL_ENVS:
        if environ.get(name):
            return environ[name]
    return None


def apply_refusal(url: str, confirm_host: str | None) -> str | None:
    """Why --apply must not run against this URL, or None when it may."""
    parsed = make_url(url)
    if parsed.get_backend_name() == "sqlite":
        return None
    host = parsed.host or "localhost"
    if host in LOCAL_HOSTS:
        return None
    if confirm_host != host:
        return (
            "refusing to delete on a non-local database server: pass --confirm-host with the "
            "server's host name to confirm"
        )
    return None


def run(conn: Connection, days: dict[str, int], now: datetime, apply: bool) -> list[Result]:
    """Counts (and with apply deletes) per target inside the caller's transaction."""
    if conn.dialect.name == "postgresql":
        conn.execute(text(f"SET LOCAL statement_timeout = '{STATEMENT_TIMEOUT}'"))
        # The cutoff is naive UTC. Pin the session time zone so it means the
        # same instant against a timestamp and a timestamptz column (P2-7).
        conn.execute(text("SET LOCAL TimeZone = 'UTC'"))
    existing = set(inspect(conn).get_table_names())
    results = []
    for target in TARGETS:
        cutoff = now - timedelta(days=days[target.option])
        if target.table not in existing:
            results.append(Result(target.table, target.description, days[target.option], cutoff, None))
            continue
        params = {"cutoff": cutoff}
        matching = conn.execute(
            text(f"SELECT count(*) FROM {target.table} WHERE {target.where}"), params
        ).scalar_one()
        result = Result(target.table, target.description, days[target.option], cutoff, matching)
        if apply and matching:
            result.deleted = conn.execute(text(f"DELETE FROM {target.table} WHERE {target.where}"), params).rowcount
        results.append(result)
    return results


def report(results: Sequence[Result], apply: bool) -> str:
    lines = ["Retention " + ("(applied)" if apply else "(dry run: nothing deleted, pass --apply to delete)")]
    for r in results:
        head = f"- {r.table}: {r.description} older than {r.days} days (before {r.cutoff:%Y-%m-%d %H:%M} UTC)"
        if r.matching is None:
            lines.append(f"{head}: table not found, skipped")
        elif apply:
            lines.append(f"{head}: {r.deleted} deleted")
        else:
            lines.append(f"{head}: {r.matching} would be deleted")
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None, environ: dict[str, str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    environ = dict(os.environ) if environ is None else environ

    url = resolve_url(args.database_url, environ)
    if not url:
        print("No database URL: pass --database-url or set RETENTION_DATABASE_URL.", file=sys.stderr)
        return EXIT_ERROR
    try:
        make_url(url)
    except ArgumentError:
        print("The database URL could not be parsed.", file=sys.stderr)
        return EXIT_ERROR
    if args.apply:
        refusal = apply_refusal(url, args.confirm_host)
        if refusal:
            print(refusal, file=sys.stderr)
            return EXIT_ERROR

    # Timestamps are UTC (naive columns, or timestamptz read in a UTC session).
    now = (
        datetime.fromisoformat(args.now)
        if args.now
        else datetime.now(timezone.utc).replace(tzinfo=None)
    )
    days = {target.option: getattr(args, target.option) for target in TARGETS}

    engine = create_engine(url)
    try:
        with engine.begin() as conn:
            results = run(conn, days, now, args.apply)
    except SQLAlchemyError as exc:
        # The exception text can contain the URL; print its class only.
        print(f"Database error: {type(exc).__name__}", file=sys.stderr)
        return EXIT_ERROR
    finally:
        engine.dispose()

    print(report(results, args.apply))
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
