"""One-time synthetic Neon staging bootstrap. Refuse any nonempty target."""

from __future__ import annotations

import json
import logging
import os
import re
import urllib.request
from contextlib import redirect_stderr, redirect_stdout
from collections.abc import Mapping
from datetime import date
from pathlib import Path
from typing import Any

from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import URL, make_url
from sqlalchemy.pool import NullPool

PROJECT = "gentle-sunset-24423698"
BRANCH = "br-still-fog-bnqpeu77"
ENDPOINT = "ep-spring-cell-bnwelhdp"
HOST = "ep-spring-cell-bnwelhdp.c-10.us-east-2.aws.neon.tech"
DATABASE = "neondb"
MIGRATOR_ROLE = "neondb_owner"
REPOSITORY = "madhurprayag1-cpu/qa-intelligence-hub"
OWNER = "madhurprayag1-cpu"
ACK = "BOOTSTRAP_EMPTY_SYNTHETIC_STAGE"
HEAD = "d5e6f7a8b9c0"


class BootstrapRefused(RuntimeError):
    """Fixed diagnostic only; never include credentials or database contents."""


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def validate_dispatch(env: Mapping[str, str]) -> None:
    if (
        env.get("GITHUB_REPOSITORY") != REPOSITORY
        or env.get("GITHUB_REF") != "refs/heads/main"
        or env.get("GITHUB_EVENT_NAME") != "workflow_dispatch"
        or env.get("GITHUB_ACTOR") != OWNER
        or env.get("GITHUB_TRIGGERING_ACTOR") != OWNER
        or not re.fullmatch(r"[0-9a-f]{40}", env.get("GITHUB_SHA", ""))
        or env.get("STAGE_BOOTSTRAP_ACK") != ACK
        or env.get("STAGING_RELEASE_ENABLED") != "false"
        or env.get("STAGING_SYNTHETIC_ONLY") != "false"
        or env.get("DATABASE_URL")
    ):
        raise BootstrapRefused("Owner/main dispatch, explicit bootstrap confirmation and disabled release required")


def validate_target(env: Mapping[str, str]) -> URL:
    if (
        env.get("STAGING_NEON_PROJECT") != PROJECT
        or env.get("STAGING_NEON_BRANCH") != BRANCH
        or env.get("STAGING_NEON_ENDPOINT") != ENDPOINT
    ):
        raise BootstrapRefused("Unexpected staging project, branch or endpoint")
    host = env.get("STAGING_NEON_HOST", "")
    role = env.get("STAGING_NEON_MIGRATOR_ROLE", "")
    database = env.get("STAGING_NEON_DATABASE", "")
    if host != HOST or role != MIGRATOR_ROLE or database != DATABASE:
        raise BootstrapRefused("Missing or invalid staging endpoint host, database or migrator role")
    try:
        url = make_url(env.get("STAGING_DATABASE_MIGRATOR_URL", ""))
    except Exception:  # noqa: BLE001 - do not expose driver or URL diagnostics
        raise BootstrapRefused("Invalid staging database connection configuration") from None
    if (
        url.drivername not in {"postgresql", "postgresql+psycopg"}
        or url.host != host
        or url.username != role
        or url.database != database
        or not url.password
        or url.port not in {None, 5432}
        or set(url.query) - {"sslmode", "channel_binding"}
        or url.query.get("sslmode") not in {"require", "verify-full"}
        or url.query.get("channel_binding", "require") != "require"
    ):
        raise BootstrapRefused("Connection must use exact direct staging endpoint, role, database and TLS")
    return url.set(drivername="postgresql+psycopg")


def get_json(path: str, key: str) -> dict[str, Any]:
    opener = urllib.request.build_opener(NoRedirect())
    request = urllib.request.Request(
        "https://console.neon.tech/api/v2" + path,
        headers={"Authorization": "Bearer " + key},
    )
    with opener.open(request, timeout=20) as response:
        return json.load(response)


def verify_neon(env: Mapping[str, str], get=get_json) -> None:
    key = env.get("STAGING_NEON_API_KEY", "")
    if not key:
        raise BootstrapRefused("Missing staging-only Neon metadata credential")
    root = f"/projects/{PROJECT}"
    branch = get(f"{root}/branches/{BRANCH}", key).get("branch", {})
    endpoint = get(f"{root}/endpoints/{ENDPOINT}", key).get("endpoint", {})
    if (
        branch.get("id") != BRANCH
        or branch.get("parent_id") is not None
        or endpoint.get("id") != ENDPOINT
        or endpoint.get("branch_id") != BRANCH
        or endpoint.get("project_id") != PROJECT
        or endpoint.get("host") != env.get("STAGING_NEON_HOST")
        or endpoint.get("type") != "read_write"
    ):
        raise BootstrapRefused("Independent staging Neon branch/endpoint binding not verified")
    roles = get(f"{root}/branches/{BRANCH}/roles", key).get("roles", [])
    databases = get(f"{root}/branches/{BRANCH}/databases", key).get("databases", [])
    if not any(role.get("name") == env.get("STAGING_NEON_MIGRATOR_ROLE") for role in roles) or not any(
        db.get("name") == env.get("STAGING_NEON_DATABASE") for db in databases
    ):
        raise BootstrapRefused("Staging Neon database/role membership not verified")


def verify_empty(engine, url: URL) -> None:
    with engine.connect() as conn, conn.begin():
        conn.execute(text("SET TRANSACTION READ ONLY"))
        actual = conn.execute(text("SELECT current_database(), current_user, current_schema()")).one()
        if tuple(actual) != (url.database, url.username, "public"):
            raise BootstrapRefused("Connected database or role does not match the approved staging target")
        # Reject user relations in any non-system schema, even if invisible to
        # the application search_path. No cleanup or guessed idempotence.
        relations = conn.execute(
            text("""
            SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
            WHERE n.nspname NOT IN ('pg_catalog','information_schema')
              AND n.nspname NOT LIKE 'pg_%'
              AND c.relkind IN ('r','p','v','m','f','S')
        """)
        ).scalar_one()
        if relations != 0:
            raise BootstrapRefused("Staging database is not empty; refusing bootstrap or automatic retry")


def proof(engine) -> dict[str, Any]:
    from app.db.database import Base
    import app.models  # noqa: F401 - register the repository's expected schema
    from app.db.seed import AIRLINES
    from app.db.seed_airports import AIRPORTS
    from app.db.seed_flights import FLIGHTS, SCHEDULE_ORIGIN, generate_schedule_flights, rolling_schedule_window

    known_users = {
        (101, "passenger@qahub.io", "Alice Passenger", "passenger", "demo"),
        (201, "qa@qahub.io", "Bob QE", "qa_engineer", "demo"),
        (301, "release@qahub.io", "Carol Release Manager", "release_manager", "demo"),
        (401, "admin@qahub.io", "Dave Administrator", "admin", "demo"),
    }
    with engine.connect() as conn, conn.begin():
        conn.execute(text("SET TRANSACTION READ ONLY"))
        tables = set(inspect(conn).get_table_names(schema="public"))
        if tables != set(Base.metadata.tables) | {"alembic_version"}:
            raise BootstrapRefused("Migrated staging table set differs from the expected schema")
        if list(conn.execute(text("SELECT version_num FROM public.alembic_version")).scalars()) != [HEAD]:
            raise BootstrapRefused("Exact Alembic head is not installed")
        users = {tuple(row) for row in conn.execute(text("SELECT id,email,name,role,source FROM public.users"))}
        if users != known_users:
            raise BootstrapRefused("Staging users differ from the four frozen synthetic personas")
        airlines = {tuple(row) for row in conn.execute(text("SELECT code,name,country,active FROM public.airlines"))}
        airports = {
            tuple(row)
            for row in conn.execute(text("SELECT code,name,city,country,timezone,active FROM public.airports"))
        }
        if airlines != {tuple(item.values()) for item in AIRLINES} or airports != {
            tuple(item.values()) for item in AIRPORTS
        }:
            raise BootstrapRefused("Synthetic reference catalog differs from repository seed data")
        # Frozen migration schedule plus fixed seed rows and the current rolling window.
        start, end = rolling_schedule_window()
        expected_flights = {
            (r["flight_number"], r["departure"]) for r in generate_schedule_flights(SCHEDULE_ORIGIN, date(2029, 12, 14))
        }
        expected_flights.update((r["flight_number"], r["departure"]) for r in FLIGHTS)
        expected_flights.update(
            (r["flight_number"], r["departure"])
            for r in generate_schedule_flights(start, end, first_day_index=(start - SCHEDULE_ORIGIN).days)
        )
        actual_flights = {
            tuple(row)
            for row in conn.execute(text("SELECT flight_number, departure_time AT TIME ZONE 'UTC' FROM public.flights"))
        }
        flight_count = conn.execute(text("SELECT count(*) FROM public.flights")).scalar_one()
        if actual_flights != expected_flights or flight_count != len(expected_flights):
            raise BootstrapRefused("Synthetic flight inventory differs from the deterministic seed schedule")
        # Reflect known metadata Tables, not identifiers supplied by inputs or live DB.
        references = {"airlines", "airports", "flights", "users"}
        from sqlalchemy import func, select

        for name, table in Base.metadata.tables.items():
            if name not in references and conn.execute(select(func.count()).select_from(table)).scalar_one() != 0:
                raise BootstrapRefused("Unexpected business or operational records after staging bootstrap")
        return {
            "alembic_head": HEAD,
            "tables": len(tables),
            "airlines": len(airlines),
            "airports": len(airports),
            "flights": flight_count,
            "synthetic_users": len(users),
            "other_rows": 0,
        }


def bootstrap(env: Mapping[str, str]) -> dict[str, Any]:
    validate_dispatch(env)
    url = validate_target(env)
    verify_neon(env)
    return _migrate_empty_database(url)


def _migrate_empty_database(url: URL) -> dict[str, Any]:
    """Only after target guards; also exercised with an independent loopback test fixture."""
    engine = create_engine(url, poolclass=NullPool, hide_parameters=True, connect_args={"connect_timeout": 10})
    try:
        verify_empty(engine, url)
        # Imports below load the app's config; set DATABASE_URL only after the
        # exact independent target and empty DB checks. Never echo the URL.
        os.environ["DATABASE_URL"] = url.render_as_string(hide_password=False)
        from vercel_migrate import check_with_guards, resolve_database_url, upgrade_with_guards
        from sqlalchemy.orm import sessionmaker
        from app.db.init_db import seed_all

        migration_url = resolve_database_url(os.environ)
        if check_with_guards(migration_url) != ((), HEAD):
            raise BootstrapRefused("Staging migration baseline or repository head is not the expected empty state")
        if upgrade_with_guards(migration_url) != HEAD:
            raise BootstrapRefused("Migration target was not the exact reviewed head")
        if check_with_guards(migration_url) != ((HEAD,), HEAD):
            raise BootstrapRefused("Read-only Alembic verification failed")
        seed_all(session_factory=sessionmaker(bind=engine, autoflush=False))
        return proof(engine)
    finally:
        engine.dispose()
        os.environ.pop("DATABASE_URL", None)


def main() -> int:
    # Driver and migration diagnostics may include unmasked connection data.
    # Suppress them entirely; only our fixed refusal/proof is emitted outside.
    previous_logging = logging.root.manager.disable
    try:
        with Path(os.devnull).open("w") as sink, redirect_stdout(sink), redirect_stderr(sink):
            logging.disable(logging.CRITICAL)
            report = bootstrap(os.environ)
    except BootstrapRefused as exc:
        print(f"[staging-bootstrap] REFUSED: {exc}")
        return 1
    except Exception:  # noqa: BLE001 - do not expose driver or URL diagnostics
        # A DB driver can include connection/query details in an exception.
        # Never print exceptions from network, migration or seed operations.
        print("[staging-bootstrap] FAILED: bootstrap operation failed; inspect isolated stage state before retry")
        return 1
    finally:
        logging.disable(previous_logging)
    print(json.dumps(report, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
