"""The owner's SQL pack (scripts/db/*.sql, docs/DB_OWNER_STEPS.md).

The owner runs these files by hand on production, so they must be right the
first time:

* static checks (any database): the committed files equal what
  scripts/db/owner_sql.py builds from the migrations, every migration that adds
  something NOT VALID is covered, the preflight is read-only and the role file
  holds only the password placeholder;
* PostgreSQL checks, on scratch copies of a freshly migrated and seeded
  database: the preflight shows 0 everywhere, validate_constraints.sql runs
  cleanly (twice) and leaves every constraint validated, the commented-out
  blocks re-create the constraints a migration can skip, a bad row is counted
  and stops VALIDATE, and the monitoring role can run scripts/db_health.py but
  can't read or write table rows.

The PostgreSQL tests exist only on a local or CI PostgreSQL server (the same
check as test_migration_roundtrip.py): they are not defined elsewhere, rather
than skipped, because the release gate counts skipped tests as not passed. A
guard test fails if CI runs on PostgreSQL without them.
"""

import importlib.util
import json
import os
import re
import subprocess
import sys
import uuid
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy.engine import make_url

from app.core.config import settings
from tests.database.test_migration_roundtrip import MIGRATIONS_DIR, _scratch_database_allowed

ROOT = Path(__file__).resolve().parents[2]
SQL_DIR = ROOT / "scripts" / "db"
PREFLIGHT = SQL_DIR / "preflight_violations.sql"
VALIDATE = SQL_DIR / "validate_constraints.sql"
ROLE = SQL_DIR / "db_health_role.sql"
DOC = ROOT / "docs" / "DB_OWNER_STEPS.md"
PASSWORD_PLACEHOLDER = "<CHOOSE_A_PASSWORD>"
# Migration a2b3c4d5e6f7 validates the NOT VALID constraints at deploy; the pack's
# database tests run on the schema just before it, where all of them are NOT VALID.
BEFORE_AUTO_VALIDATE = "f6a7b8c9d0e1"
SKIPPABLE = (
    "uq_flights_flight_number_departure_time",
    "ex_healthcare_appointments_practitioner_no_overlap",
    "uq_ecommerce_orders_payment_transaction_id",
)

_spec = importlib.util.spec_from_file_location("owner_sql", SQL_DIR / "owner_sql.py")
owner_sql = importlib.util.module_from_spec(_spec)
sys.modules["owner_sql"] = owner_sql  # dataclasses resolve annotations through sys.modules
_spec.loader.exec_module(owner_sql)

NOT_VALID_NAMES = [c.name for c in owner_sql._not_valid_constraints()]


def split_sql(text: str) -> list[str]:
    """Statements of a SQL file: drops ``--`` comment lines, keeps ``$$`` bodies whole."""
    code = "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("--"))
    statements, current, in_dollar, in_quote = [], [], False, False
    i = 0
    while i < len(code):
        if not in_quote and code.startswith("$$", i):
            in_dollar = not in_dollar
            current.append("$$")
            i += 2
            continue
        char = code[i]
        if char == "'" and not in_dollar:
            in_quote = not in_quote
        if char == ";" and not in_dollar and not in_quote:
            statements.append("".join(current).strip())
            current = []
        else:
            current.append(char)
        i += 1
    tail = "".join(current).strip()
    assert not tail, f"statement without a final semicolon: {tail[:80]}"
    return [s for s in statements if s]


def commented_add_statements() -> list[str]:
    """The commented-out SQL that re-adds the constraints a migration can skip."""
    text = VALIDATE.read_text(encoding="utf-8")
    tail = text[text.index("-- Constraints a migration SKIPS") :]
    return [line[3:].rstrip(";") for line in tail.splitlines() if re.match(r"-- (CREATE|ALTER) ", line)]


# --- static checks (any database) -------------------------------------------------


def test_committed_sql_matches_the_migrations():
    for path, expected in owner_sql.outputs().items():
        assert path.read_text(encoding="utf-8") == expected, (
            f"{path.relative_to(ROOT)} is stale: run python scripts/db/owner_sql.py"
        )
    assert owner_sql.main(["--check"]) == 0


def test_every_migration_that_adds_not_valid_is_covered():
    found = owner_sql.migrations_with_not_valid()
    assert found == set(owner_sql.HANDLED_REVISIONS), (
        "a migration adds (or no longer adds) NOT VALID constraints: list them in "
        f"scripts/db/owner_sql.py _not_valid_constraints and regenerate. Found {sorted(found)}"
    )


def test_drift_scanner_sees_new_not_valid_sql_but_not_prose(tmp_path, monkeypatch):
    (tmp_path / "abc123_prose.py").write_text(
        '"""Adds a CHECK NOT VALID (prose only)."""\nrevision: str = "abc123"\n', encoding="utf-8"
    )
    (tmp_path / "def456_sql.py").write_text(
        '"""New constraint."""\nfrom alembic import op\nrevision: str = "def456"\n\n'
        "def upgrade():\n"
        '    op.execute("ALTER TABLE t ADD CONSTRAINT ck_t CHECK (x > 0) NOT  VALID")\n',
        encoding="utf-8",
    )
    monkeypatch.setattr(owner_sql, "VERSIONS_DIR", tmp_path)
    assert owner_sql.migrations_with_not_valid() == {"def456"}
    assert owner_sql.main(["--check"]) == 1


def test_validate_file_validates_each_not_valid_constraint_once():
    statements = split_sql(VALIDATE.read_text(encoding="utf-8"))
    assert statements[0] == f"SET lock_timeout = '{owner_sql.LOCK_TIMEOUT}'"
    validated = []
    for statement in statements[1:]:
        match = re.fullmatch(r"ALTER TABLE (\w+) VALIDATE CONSTRAINT (\w+)", statement)
        assert match, f"only VALIDATE statements may run uncommented: {statement}"
        validated.append(match.group(2))
    assert validated == NOT_VALID_NAMES
    assert len(set(validated)) == len(validated) == 47
    # The skippable constraints are present only as commented-out SQL.
    adds = commented_add_statements()
    for name in SKIPPABLE:
        assert any(name in statement for statement in adds), name


def test_preflight_is_read_only_and_prints_counts_only():
    statements = split_sql(PREFLIGHT.read_text(encoding="utf-8"))
    assert statements[0] == "BEGIN READ ONLY"
    assert statements[1].startswith("SET LOCAL statement_timeout")
    assert statements[-1] == "ROLLBACK"
    (query,) = statements[2:-1]
    assert not re.search(r"\b(INSERT|UPDATE|DELETE|ALTER|DROP|CREATE|TRUNCATE|GRANT)\b", query, re.IGNORECASE)
    # Every row's value is a count or a 0/1 flag, never a column of the table.
    assert (
        len(re.findall(r"\(SELECT count\(\*\)|\(SELECT CASE WHEN count\(\*\)", query)) == query.count("UNION ALL") + 1
    )
    for name in NOT_VALID_NAMES + list(SKIPPABLE):
        assert f"'{name}'" in query


def test_role_file_holds_only_the_password_placeholder():
    text = ROLE.read_text(encoding="utf-8")
    assert re.findall(r"PASSWORD\s+'([^']*)'", text) == [PASSWORD_PLACEHOLDER]
    assert "CREATE EXTENSION IF NOT EXISTS pg_stat_statements" in text
    assert "GRANT pg_read_all_stats TO qa_hub_monitor" in text
    assert not re.search(r"GRANT\s+(SELECT|INSERT|UPDATE|DELETE|ALL)\b", text, re.IGNORECASE)


def test_owner_doc_names_every_file_in_order():
    text = DOC.read_text(encoding="utf-8")
    positions = [
        text.index(name)
        for name in (
            "preflight_violations.sql",
            "validate_constraints.sql",
            "db_health_role.sql",
            "DB_HEALTH_DATABASE_URL",
        )
    ]
    assert positions == sorted(positions)


def test_owner_sql_tests_are_defined_on_ci_postgres():
    on_ci_postgres = os.environ.get("CI") == "true" and make_url(settings.database_url).get_backend_name() == (
        "postgresql"
    )
    defined = "test_fresh_database_preflight_is_all_zero" in globals()
    assert defined == _scratch_database_allowed()
    if on_ci_postgres:
        assert defined, "CI runs on PostgreSQL but the owner SQL pack tests are not defined"


# --- PostgreSQL checks -------------------------------------------------------------

if _scratch_database_allowed():
    import psycopg
    from sqlalchemy import create_engine, text

    def _url(name: str, driver: str = "postgresql+psycopg") -> str:
        return (
            make_url(settings.database_url).set(drivername=driver, database=name).render_as_string(hide_password=False)
        )

    def _admin():
        return create_engine(settings.database_url, isolation_level="AUTOCOMMIT")

    def _run(name: str, statements: list[str]) -> list[tuple]:
        """Runs statements in one autocommit session; returns the rows of the last query."""
        rows: list[tuple] = []
        with psycopg.connect(_url(name, "postgresql"), autocommit=True) as conn:
            for statement in statements:
                cursor = conn.execute(statement)
                if cursor.description is not None:
                    rows = cursor.fetchall()
        return rows

    def _preflight(name: str) -> dict[tuple[str, str], int]:
        rows = _run(name, split_sql(PREFLIGHT.read_text(encoding="utf-8")))
        assert [row[0] for row in rows] == list(range(1, len(rows) + 1))
        return {(row[1], row[3]): row[4] for row in rows}

    def _not_validated(name: str) -> list[str]:
        rows = _run(name, ["SELECT conname FROM pg_constraint WHERE NOT convalidated ORDER BY conname"])
        return [row[0] for row in rows]

    @pytest.fixture(scope="module")
    def seeded_template():
        """A database seeded the way CI and production are, migrated to the release
        before a2b3c4d5e6f7: that migration validates every constraint it can at
        deploy, and this pack is for the ones it leaves NOT VALID (old bad rows)."""
        assert _scratch_database_allowed(), "refusing to create a scratch database on a non-local server"
        name = f"{make_url(settings.database_url).database}_ownertpl_{uuid.uuid4().hex[:8]}"
        admin = _admin()
        with admin.connect() as conn:
            conn.execute(text(f'CREATE DATABASE "{name}"'))
        try:
            config = Config()
            config.set_main_option("script_location", str(MIGRATIONS_DIR))
            with pytest.MonkeyPatch.context() as mp:
                mp.setattr(settings, "database_url", _url(name))  # migrations/env.py reads settings
                command.upgrade(config, BEFORE_AUTO_VALIDATE)
            env = {**os.environ, "DATABASE_URL": _url(name)}
            for seed in ("app.db.seed", "app.db.seed_airports", "app.db.seed_flights"):
                subprocess.run(
                    [sys.executable, "-m", seed], cwd=ROOT / "backend", env=env, check=True, capture_output=True
                )
            yield name
        finally:
            with admin.connect() as conn:
                conn.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
            admin.dispose()

    @pytest.fixture()
    def fresh_db(seeded_template):
        """A copy of the seeded template for one test."""
        name = f"{make_url(settings.database_url).database}_owner_{uuid.uuid4().hex[:8]}"
        admin = _admin()
        with admin.connect() as conn:
            conn.execute(text(f'CREATE DATABASE "{name}" TEMPLATE "{seeded_template}"'))
        try:
            yield name
        finally:
            with admin.connect() as conn:
                conn.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
            admin.dispose()

    def test_fresh_database_preflight_is_all_zero(fresh_db):
        assert sorted(_not_validated(fresh_db)) == sorted(NOT_VALID_NAMES)
        results = _preflight(fresh_db)
        assert len(results) == len(NOT_VALID_NAMES) + 2 * len(SKIPPABLE) + 1
        assert {key: value for key, value in results.items() if value != 0} == {}

    def test_validate_runs_cleanly_and_validates_every_constraint(fresh_db):
        statements = split_sql(VALIDATE.read_text(encoding="utf-8"))
        _run(fresh_db, statements)
        assert _not_validated(fresh_db) == []
        _run(fresh_db, statements)  # re-running is a no-op
        assert set(_preflight(fresh_db).values()) == {0}

    def test_commented_blocks_re_add_the_skippable_constraints(fresh_db):
        _run(
            fresh_db,
            [
                "ALTER TABLE flights DROP CONSTRAINT uq_flights_flight_number_departure_time",
                "ALTER TABLE healthcare_appointments DROP CONSTRAINT ex_healthcare_appointments_practitioner_no_overlap",
                "ALTER TABLE ecommerce_orders DROP CONSTRAINT uq_ecommerce_orders_payment_transaction_id",
            ],
        )
        missing = {item: value for (item, measure), value in _preflight(fresh_db).items() if value}
        assert missing == dict.fromkeys(SKIPPABLE, 1)

        _run(fresh_db, commented_add_statements())
        assert set(_preflight(fresh_db).values()) == {0}
        kinds = dict(
            _run(
                fresh_db,
                [
                    "SELECT conname, contype::text FROM pg_constraint WHERE conname IN ("
                    + ", ".join(f"'{name}'" for name in SKIPPABLE)
                    + ")"
                ],
            )
        )
        assert kinds == {SKIPPABLE[0]: "u", SKIPPABLE[1]: "x", SKIPPABLE[2]: "u"}

    def test_preflight_counts_an_old_bad_row_and_validate_refuses_it(fresh_db):
        # An old row from before the CHECK existed: re-create the NOT VALID state around it.
        _run(
            fresh_db,
            [
                "ALTER TABLE ecommerce_products DROP CONSTRAINT ck_ecommerce_products_stock_non_negative",
                "INSERT INTO ecommerce_products (sku, name, category, price, stock_quantity, weight_kg, is_active) "
                "VALUES ('SKU-OWNER-NEG', 'Oversold', 'test', 5, -2, 0.5, true)",
                "ALTER TABLE ecommerce_products ADD CONSTRAINT ck_ecommerce_products_stock_non_negative "
                "CHECK (stock_quantity >= 0) NOT VALID",
            ],
        )
        problems = {key: value for key, value in _preflight(fresh_db).items() if value}
        assert problems == {("ck_ecommerce_products_stock_non_negative", "violating rows (check)"): 1}
        with pytest.raises(psycopg.errors.CheckViolation):
            _run(fresh_db, split_sql(VALIDATE.read_text(encoding="utf-8")))
        # Statements before the failing one stay validated; the failing one does not.
        assert _not_validated(fresh_db) == ["ck_ecommerce_products_stock_non_negative"]

    def test_health_role_runs_db_health_and_cannot_touch_rows(fresh_db):
        role = f"qa_hub_monitor_{uuid.uuid4().hex[:8]}"
        password = uuid.uuid4().hex
        sql = ROLE.read_text(encoding="utf-8").replace(PASSWORD_PLACEHOLDER, password)
        sql = re.sub(r"\bqa_hub_monitor\b", role, sql)  # role names are cluster-wide: keep tests apart
        try:
            _run(fresh_db, split_sql(sql))
            role_url = make_url(_url(fresh_db, "postgresql")).set(username=role, password=password)
            role_url = role_url.render_as_string(hide_password=False)

            result = subprocess.run(
                [
                    sys.executable,
                    str(ROOT / "scripts" / "db_health.py"),
                    "--format",
                    "json",
                    "--plan-limit-mb",
                    "1000000",
                ],
                env={**os.environ, "DB_HEALTH_DATABASE_URL": role_url},
                capture_output=True,
                text=True,
                check=False,
            )
            assert result.returncode == 0, result.stdout + result.stderr
            report = json.loads(result.stdout)
            assert "public.flights" in json.dumps(report)
            assert password not in result.stdout + result.stderr

            with psycopg.connect(role_url, autocommit=True) as conn:
                assert conn.execute("SHOW default_transaction_read_only").fetchone() == ("on",)
                with pytest.raises(psycopg.errors.InsufficientPrivilege):
                    conn.execute("SELECT count(*) FROM flights")
                conn.execute("SET default_transaction_read_only = off")
                with pytest.raises(psycopg.errors.InsufficientPrivilege):
                    conn.execute("DELETE FROM airlines")
        finally:
            _run(fresh_db, [f'DROP OWNED BY "{role}"'] if _role_exists(role) else [])
            if _role_exists(role):
                _run(fresh_db, [f'DROP ROLE "{role}"'])

    def _role_exists(role: str) -> bool:
        with psycopg.connect(_url(make_url(settings.database_url).database, "postgresql")) as conn:
            return conn.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (role,)).fetchone() is not None
