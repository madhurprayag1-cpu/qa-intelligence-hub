"""Independent PostgreSQL diagnostic runner. Never release authority.
Run with exact candidate checkout and already migrated disposable local PG.
No default DB; refuse remote hosts, stale source, or missing PG.
--plan verifies immutable prior contracts only; not runtime evidence.
"""

from __future__ import annotations
import argparse
import ast
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlsplit

BASE = "e2743f7f85eb46d0de864e81c6fac3790ba71272"
TEST = "tests/database/test_check_constraints.py"
M1 = "backend/migrations/versions/c8d9e0f1a2b3_check_constraints_and_list_indexes.py"
M2 = "backend/migrations/versions/a9b0c1d2e3f4_flights_available_seats_within_capacity.py"
PIN = {
    TEST: "d1dd04fbed2fc38bc92fb49a8b745fdc1bb11a26",
    M1: "9e3c8af6823101011f80b1fab0af2cac1b990671",
    M2: "a533e7223638f668b056fc14cfaf368443e709ea",
    "backend/app/models/booking.py": "c796c1b5018f90e54174e6aef94ed6b7e35c323b",
}
# The test file gained evidence-recording lines after the baseline. Its baseline blob and
# the fingerprint of the baseline's VIOLATIONS list stay pinned, so the expected values
# still come from the prior contract and not from the edited file.
PRIOR_BLOB = {TEST: "8661a766a5ea53bb7dc8699f5aa449515ecfe6fe"}
PRIOR_VIOLATIONS_SHA256 = "b836c0f0f872c5cbd5d470950e69568792d7cf562eacd447f19f87b4cee6d29e"
TABLES = {
    "flight": "flights",
    "booking": "bookings",
    "payment": "payments",
    "product": "ecommerce_products",
    "order": "ecommerce_orders",
    "return": "ecommerce_returns",
    "transaction": "fintech_transactions",
    "subscriber": "telecom_subscribers",
    "cdr": "telecom_cdrs",
    "gate_run": "quality_gate_runs",
    "trace": "requirement_traces",
    "incident": "production_incidents",
}


def blob(b):
    return hashlib.sha1(b"blob " + str(len(b)).encode() + b"\0" + b).hexdigest()


def get(root, rev, path):
    return subprocess.check_output(["git", "-C", str(root), "show", rev + ":" + path])


def contracts(root, candidate):
    # The pins are content hashes, so the checked-out files equal the baseline's files
    # exactly. The baseline commit itself is compared only where history is present:
    # shallow checkouts (the primary CI job uses depth 2) do not contain it.
    have_base = (
        subprocess.run(["git", "-C", str(root), "cat-file", "-e", BASE + "^{commit}"], check=False).returncode == 0
    )
    for path, digest in PIN.items():
        if have_base:
            assert blob(get(root, BASE, path)) == PRIOR_BLOB.get(path, digest)
        assert blob(get(root, candidate, path)) == digest
        assert blob((root / path).read_bytes()) == digest
    tree = ast.parse((root / TEST).read_bytes())
    vio = next(
        n.value
        for n in tree.body
        if isinstance(n, ast.Assign) and isinstance(n.targets[0], ast.Name) and n.targets[0].id == "VIOLATIONS"
    )
    assert isinstance(vio, ast.List) and len(vio.elts) == 40
    assert hashlib.sha256(ast.dump(vio).encode()).hexdigest() == PRIOR_VIOLATIONS_SHA256
    by = {}
    seen = {}
    for case in vio.elts:
        kind, change, name = case.elts
        kind, name = ast.literal_eval(kind), ast.literal_eval(name)
        suffix = ""
        if name == "ck_flights_available_seats_within_capacity":
            suffix = str(seen.get(name, 0))
            seen[name] = seen.get(name, 0) + 1
        by[f"test_bad_row_is_refused[{name}{suffix}]"] = {
            "kind": "reject",
            "table": TABLES[kind],
            "operation": "INSERT",
            "sqlstate": "23514",
            "constraints": name.split("|"),
            "expected_input": {
                ast.literal_eval(k): (
                    ast.literal_eval(v.args[0])
                    if isinstance(v, ast.Call) and isinstance(v.func, ast.Name) and v.func.id == "Decimal"
                    else ast.literal_eval(v)
                )
                for k, v in zip(change.keys, change.values)
            },
        }
    enum = next(
        n
        for n in ast.parse((root / "backend/app/models/booking.py").read_bytes()).body
        if isinstance(n, ast.ClassDef) and n.name == "BookingStatus"
    )
    statuses = [ast.literal_eval(n.value) for n in enum.body if isinstance(n, ast.Assign)]
    assert statuses == ["CONFIRMED", "PAID", "CANCELLED"]
    good = [("booking", {"status": s}) for s in statuses] + [
        ("payment", {"status": "REFUNDED"}),
        ("payment", {"amount": "0.01"}),
        ("return", {"status": "DISBURSED"}),
        ("order", {"total_amount": 0}),
        ("gate_run", {"status": "FAILED"}),
        ("incident", {"status": "RESOLVED"}),
        ("trace", {"status": "PLAN_READY_FOR_CONTROLLED_IMPLEMENTATION"}),
        ("flight", {"available_seats": 0}),
        ("flight", {"available_seats": 10}),
    ]
    for i, (kind, change) in enumerate(good):
        by[f"test_values_the_code_writes_are_accepted[{kind}-overrides{i}]"] = {
            "kind": "accept",
            "table": TABLES[kind],
            "operation": "INSERT",
            "expected_input": change,
        }
    by["test_sold_out_stock_is_accepted"] = {
        "kind": "accept",
        "table": "ecommerce_products",
        "operation": "INSERT",
        "expected_input": {"stock_quantity": 0},
    }
    for value in (-2, 11):
        by[f"test_updating_a_flight_out_of_its_seat_range_is_refused[{value}]"] = {
            "kind": "reject",
            "table": "flights",
            "operation": "UPDATE",
            "sqlstate": "23514",
            "constraints": ["ck_flights_available_seats_within_capacity"],
            "expected_input": {"available_seats": value},
        }
    by["test_flight_instance_key_is_unique"] = {
        "kind": "unique_then_accept",
        "table": "flights",
        "sqlstate": "23505",
        "constraints": ["uq_flights_flight_number_departure_time"],
    }
    by["test_checks_are_installed_and_validated_at_head_on_postgres"] = {"kind": "catalog"}
    for name in (
        "test_migration_conditions_match_the_models",
        "test_status_checks_cover_the_enums_the_code_writes",
        "test_one_of_builds_an_in_list_and_rejects_quotes",
    ):
        by[name] = {"kind": "structural_unverified"}
    assert len(by) == 60
    return by


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--repo", type=Path, required=True)
    p.add_argument("--plan", action="store_true")
    p.add_argument("--run-disposable-postgres", action="store_true")
    p.add_argument("--output", type=Path)
    args = p.parse_args()
    root = args.repo.resolve()
    CANDIDATE = subprocess.check_output(["git", "-C", str(root), "rev-parse", "HEAD"]).decode().strip()
    if os.environ.get("GITHUB_SHA") and os.environ["GITHUB_SHA"] != CANDIDATE:
        raise SystemExit("Refused: checkout is not GITHUB_SHA")
    by = contracts(root, CANDIDATE)
    if args.plan:
        print(
            json.dumps(
                {
                    "candidate": CANDIDATE,
                    "prior": BASE,
                    "case_count": len(by),
                    "planned_runtime": 57,
                    "structural_not_proven": 3,
                    "contracts": by,
                },
                indent=2,
                sort_keys=True,
            )
        )
        return 0
    # Require exact checkout, not a changed working copy; do not auto-create DB or run migrations.
    assert subprocess.check_output(["git", "-C", str(root), "rev-parse", "HEAD"]).decode().strip() == CANDIDATE
    if not args.run_disposable_postgres:
        raise SystemExit("Refused: --run-disposable-postgres explicit scope required")
    dsn = os.environ.get("QA_DISPOSABLE_POSTGRES_DSN", "")
    u = urlsplit(dsn)
    if (
        u.scheme != "postgresql"
        or u.hostname != "127.0.0.1"
        or u.query
        or u.fragment
        or not re.fullmatch(r"/qa_hub_proof_[a-z0-9_]{1,32}", u.path)
    ):
        raise SystemExit("Refused: explicit disposable loopback PostgreSQL DB named qa_hub_proof_* required")
    assert not subprocess.check_output(["git", "-C", str(root), "status", "--porcelain"])
    # Ignore ambient settings for application database/provider; no secret in output.
    os.environ.update(
        DATABASE_URL=dsn,
        REQUIRE_POSTGRES="1",
        ENVIRONMENT="test",
        AI_PROVIDER="mock",
        SENTRY_DSN="",
        OPENAI_API_KEY="",
        GEMINI_API_KEY="",
        ANTHROPIC_API_KEY="",
    )
    for key in ("VERCEL", "VERCEL_ENV", "APP_ENV", "RENDER", "RAILWAY_ENVIRONMENT_NAME", "FLY_APP_NAME"):
        os.environ.pop(key, None)
    import psycopg
    from psycopg import sql
    import pytest

    os.chdir(root)
    sys.path[:0] = [str(root / "backend"), str(root)]
    # Independent read channel to the fresh, already candidate-migrated DB.
    con = psycopg.connect(dsn, autocommit=True, connect_timeout=3)
    assert con.execute("SELECT current_database()").fetchone()[0] == u.path[1:]
    # Client-side check: inet_server_addr() is the container's bridge IP when PostgreSQL
    # runs as a Docker service (CI), so it cannot prove loopback. The address this
    # connection actually reached is what matters.
    assert con.info.hostaddr in ("127.0.0.1", "::1"), con.info.hostaddr
    assert (
        con.execute(
            "SELECT count(*) FROM information_schema.tables WHERE table_name='alembic_version' AND table_schema='public'"
        ).fetchone()[0]
        == 1
    )
    assert con.execute("SELECT version_num FROM public.alembic_version").fetchall() == [("d5e6f7a8b9c0",)]
    from sqlalchemy import event
    from app.db.database import engine

    assert engine.dialect.name == "postgresql"
    traces = {}
    active = None
    reports = {}
    before = {}
    after = {}

    def op(statement):
        m = re.match(r'^\s*(INSERT\s+INTO|UPDATE)\s+["]?([a-z_]+)["]?', statement, re.I)
        return (m.group(1).split()[0].upper(), m.group(2)) if m else (None, None)

    def count(table):
        return con.execute(sql.SQL("SELECT count(*) FROM {}").format(sql.Identifier(table))).fetchone()[0]

    def observe_values(params, spec):
        if not isinstance(params, dict):
            return {}
        return {
            k: str(params[k]) if type(params[k]) not in (str, int, bool) else params[k]
            for k in spec.get("expected_input", {})
            if k in params
        }

    def values_match(ev, spec):
        wanted = spec.get("expected_input", {})
        return ev.get("observed_values", {}) == wanted

    def err(ctx):
        if active is None:
            return
        e = ctx.original_exception
        operation, table = op(ctx.statement or "")
        traces[active].append(
            {
                "success": False,
                "operation": operation,
                "table": table,
                "sqlstate": getattr(e, "sqlstate", None),
                "constraint": getattr(getattr(e, "diag", None), "constraint_name", None),
                "observed_values": observe_values(ctx.parameters, by[active]),
            }
        )

    def done(conn, cursor, statement, params, ctx, many):
        if active is None:
            return
        operation, table = op(statement)
        if operation:
            traces[active].append(
                {
                    "success": True,
                    "operation": operation,
                    "table": table,
                    "rowcount": cursor.rowcount,
                    "observed_values": observe_values(params, by[active]),
                }
            )

    event.listen(engine, "handle_error", err)
    event.listen(engine, "after_cursor_execute", done)

    class Observe:
        @pytest.hookimpl(hookwrapper=True)
        def pytest_runtest_call(self, item):
            nonlocal active
            active = item.name
            traces[active] = []
            spec = by.get(active, {})
            if "table" in spec:
                before[active] = count(spec["table"])
            try:
                yield
            finally:
                active = None

        def pytest_runtest_logreport(self, report):
            name = report.nodeid.split("::")[-1]
            reports.setdefault(name, {})[report.when] = report.outcome
            if report.when == "teardown" and name in before:
                after[name] = count(by[name]["table"])

    observed = []
    try:
        exitcode = pytest.main(["-q", "-p", "no:cacheprovider", TEST], plugins=[Observe()])
        # Frozen migration constraints names: baseline plus newer seat + stock and unique from prior tests.
        # Dynamic names are reviewed from pinned migration AST; no candidate test outcomes are authoritative.
        checks = {x for spec in by.values() for x in spec.get("constraints", []) if x.startswith("ck_")}
        checks.update(
            "ck_quality_gate_runs_" + x + "_non_negative"
            for x in (
                "total_tests",
                "passed_tests",
                "skipped_tests",
                "critical_defects",
                "contract_failures",
                "security_vulnerabilities",
            )
        )
        catalog = {
            name: valid
            for name, valid in con.execute(
                "SELECT conname, convalidated FROM pg_constraint JOIN pg_namespace n ON n.oid=connamespace WHERE n.nspname='public' AND contype='c'"
            ).fetchall()
        }
        for name, spec in by.items():
            valid = reports.get(name) == {"setup": "passed", "call": "passed", "teardown": "passed"}
            ev = [x for x in traces.get(name, []) if x.get("table") == spec.get("table")]
            unchanged = name in before and before[name] == after.get(name)
            kind = spec["kind"]
            ok = False
            if kind == "reject":
                ok = (
                    valid
                    and unchanged
                    and len(ev) == 1
                    and not ev[0]["success"]
                    and ev[0]["operation"] == spec["operation"]
                    and ev[0]["sqlstate"] == spec["sqlstate"]
                    and ev[0]["constraint"] in spec["constraints"]
                    and values_match(ev[0], spec)
                )
            elif kind == "accept":
                ok = (
                    valid
                    and unchanged
                    and len(ev) == 1
                    and ev[0]["success"]
                    and ev[0]["operation"] == "INSERT"
                    and ev[0]["rowcount"] == 1
                    and values_match(ev[0], spec)
                )
            elif kind == "unique_then_accept":
                ok = (
                    valid
                    and unchanged
                    and len(ev) == 2
                    and not ev[0]["success"]
                    and ev[0]["sqlstate"] == "23505"
                    and ev[0]["constraint"] in spec["constraints"]
                    and ev[1]["success"]
                )
            elif kind == "catalog":
                ok = valid and all(catalog.get(n) is True for n in checks)
            # Structural cases deliberately remain not independently runtime verified.
            observed.append(
                {
                    "stable_id": "pytest::tests.database.test_check_constraints::" + name,
                    "contract": spec,
                    "observed_sql": ev,
                    "native_stage_outcomes": reports.get(name),
                    "persistent_row_count_unchanged": unchanged if name in before else None,
                    "conformant_review_only": ok,
                }
            )
        out = json.dumps(
            {
                "candidate": CANDIDATE,
                "prior": BASE,
                "actual_pytest_exit": int(exitcode),
                "cases": observed,
                "conformant_review_only": sum(x["conformant_review_only"] for x in observed),
                "protected_authority": False,
            },
            sort_keys=True,
        )
        print(out)
        if args.output:
            args.output.write_text(out + "\n")
        return 0 if exitcode == 0 and sum(x["conformant_review_only"] for x in observed) == 57 else 1
    finally:
        event.remove(engine, "handle_error", err)
        event.remove(engine, "after_cursor_execute", done)
        con.close()


if __name__ == "__main__":
    raise SystemExit(main())
