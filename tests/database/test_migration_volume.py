"""Migration duration and locks at realistic data volume (gap review S5).

test_migration_roundtrip.py and test_vercel_migrate_postgres.py run every
migration on an empty (or reference-data only) database, so a migration that
rewrites or validates a large table looks instant there and only shows its
real cost in production. These tests:

* build a database at the revision before head (the state production is in
  just before the next deploy), then bulk-load tens of thousands of rows into
  the large tables with ``INSERT ... SELECT generate_series`` (seconds, not
  minutes);
* upgrade it to head through ``vercel_migrate.upgrade_with_guards`` (the
  production path) with a short ``lock_timeout`` and a ``statement_timeout``
  equal to the time budget, measure the duration and the tables it locks
  ACCESS EXCLUSIVE, and assert the duration stays under the budget;
* run head -> previous -> head at the same volume, each step under the budget,
  and check that no row is lost.

The whole upgrade runs in one transaction, so its duration is also the
longest time any table it locks is blocked for live traffic.

Tunables (environment variables, all optional):

* ``MIGRATION_VOLUME_ROWS``: base row count, default 20000. Child tables
  (bookings, payments, CDRs, observations, transactions) get twice that.
* ``MIGRATION_VOLUME_BUDGET_SECONDS``: per-step budget, default 60.

Like the two files above, these create and drop scratch databases, so they
only exist on a local/CI PostgreSQL server (``_scratch_database_allowed`` is
the same check). On any other database (the hermetic SQLite default) the
volume tests are not defined at all instead of being skipped, because the
release gate counts skipped tests as not passed; a guard test then makes sure
the CI backend job (local PostgreSQL) always defines them.
"""

import os
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, event, inspect, text
from sqlalchemy.engine import Engine, make_url

from app.core.config import settings
from vercel_migrate import load_script_directory, upgrade_with_guards

LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}
ALLOWED_HOSTS = LOCAL_HOSTS | {
    h.strip() for h in os.environ.get("MIGRATION_ROUNDTRIP_ALLOWED_HOSTS", "").split(",") if h.strip()
}


def _scratch_database_allowed() -> bool:
    url = make_url(settings.database_url)
    return (
        url.get_backend_name() == "postgresql"
        and (url.host or "localhost") in ALLOWED_HOSTS
        and settings.environment.lower() not in {"production", "prod"}
    )


def test_volume_tests_are_defined_on_ci_postgres():
    """The CI backend job runs on a local PostgreSQL: the volume tests must exist there.

    Guards against a CI change (another host, another dialect) silently
    dropping the volume tests, since they are not defined off PostgreSQL.
    """
    on_ci_postgres = os.environ.get("CI") == "true" and make_url(
        settings.database_url
    ).get_backend_name() == "postgresql"
    defined = "test_upgrade_to_head_at_volume_stays_under_budget" in globals()
    assert defined == _scratch_database_allowed()
    if on_ci_postgres:
        assert defined, (
            "CI runs on PostgreSQL but the migration volume tests are not defined; "
            "the database host must be local or listed in MIGRATION_ROUNDTRIP_ALLOWED_HOSTS"
        )


ROWS = int(os.environ.get("MIGRATION_VOLUME_ROWS", "20000"))
BUDGET_SECONDS = float(os.environ.get("MIGRATION_VOLUME_BUDGET_SECONDS", "60"))
# DDL must not queue behind live traffic for long; the whole step must finish in budget.
LOCK_TIMEOUT = "5s"
STATEMENT_TIMEOUT = f"{int(BUDGET_SECONDS * 1000)}ms"

MIGRATIONS_DIR = Path(__file__).resolve().parents[2] / "backend" / "migrations"


def _volume_recipes(rows: int) -> list:
    """(table, row count, {column: SQL expression over g}, optional FROM-clause join).

    Parents come before children. ``g`` runs 1..count. Columns left out must
    have a server default or be nullable; _seed checks that up front so a
    schema change fails with a clear message instead of a NOT NULL error.
    """
    subscribers = max(rows // 4, 1)
    orders = max(rows // 2, 1)
    patients = max(rows // 4, 1)
    accounts = max(rows // 4, 1)
    return [
        (
            "bookings",
            rows * 2,
            {
                "reference": "'VOL' || lpad(g::text, 9, '0')",
                "flight_id": "f.id",
                "passenger_name": "'Passenger ' || g",
                "passenger_email": "'passenger' || g || '@example.test'",
                "seats": "1 + g % 3",
                "total_amount": "(100 + g % 400)::numeric(10, 2)",
                "status": "(ARRAY['CONFIRMED', 'CANCELLED'])[1 + g % 2]",
                "created_at": "now()",
            },
            "JOIN (SELECT id, row_number() OVER (ORDER BY id) - 1 AS rn FROM flights) f "
            "ON f.rn = g % (SELECT count(*) FROM flights)",
        ),
        (
            "payments",
            rows * 2,
            {
                "booking_id": "b.id",
                "amount": "(100 + g % 400)::numeric(10, 2)",
                "method": "'CREDIT_CARD'",
                "status": "'PAID'",
                "created_at": "now()",
                "currency": "'USD'",
                "three_ds_required": "false",
                "three_ds_status": "'NOT_REQUIRED'",
                "authorization_status": "'AUTHORIZED'",
                "retry_count": "0",
                "updated_at": "now()",
            },
            "JOIN (SELECT id, row_number() OVER (ORDER BY id) - 1 AS rn FROM bookings) b "
            "ON b.rn = g % (SELECT count(*) FROM bookings)",
        ),
        (
            "telecom_subscribers",
            subscribers,
            {
                "subscriber_id": "'SUB-' || g",
                "msisdn": "'1555' || lpad(g::text, 7, '0')",
                "iccid": "'8901' || lpad(g::text, 15, '0')",
                "imsi": "'31026' || lpad(g::text, 10, '0')",
                "plan_id": "'PLAN-' || g % 5",
            },
            "",
        ),
        (
            "telecom_cdrs",
            rows * 2,
            {
                "cdr_id": "'CDR-' || g",
                "msisdn": f"'1555' || lpad((1 + g % {subscribers})::text, 7, '0')",
                "destination": "'1666' || lpad(g::text, 7, '0')",
                "call_type": "(ARRAY['voice', 'sms', 'data'])[1 + g % 3]",
                "duration_seconds": "g % 3600",
                "rated_amount": "((g % 500) / 10.0)::numeric(10, 2)",
                "billed": "g % 2 = 0",
            },
            "",
        ),
        (
            # Returns below name SKU-1, and ecommerce_returns.sku references
            # ecommerce_products.sku since migration e5f6a7b8c9d0.
            "ecommerce_products",
            1,
            {"sku": "'SKU-1'", "name": "'Volume product'", "category": "'ELECTRONICS'", "price": "10.00"},
            "",
        ),
        (
            "ecommerce_orders",
            orders,
            {
                "order_id": "'ORD-' || g",
                "customer_id": "'CUST-' || g % 2000",
                "customer_email": "'customer' || g % 2000 || '@example.test'",
                "items": "'[{\"sku\": \"SKU-1\", \"quantity\": 1}]'::json",
                "subtotal": "(10 + g % 90)::numeric(10, 2)",
                "total_amount": "(10 + g % 90)::numeric(10, 2)",
                "shipping_address": "'{\"country\": \"US\"}'::json",
                "payment_transaction_id": "'TXN-' || g",
            },
            "",
        ),
        (
            "ecommerce_returns",
            rows // 2,
            {
                "return_id": "'RET-' || g",
                "order_id": f"'ORD-' || (1 + g % {orders})",
                "sku": "'SKU-1'",
                "reason": "'damaged in transit'",
                "refund_amount": "10.00",
            },
            "",
        ),
        (
            "healthcare_patients",
            patients,
            {
                "id": "'PAT-' || g",
                "family_name": "'Patient' || g",
                "given_names": "'[\"Test\"]'::json",
                "gender": "(ARRAY['female', 'male', 'other', 'unknown'])[1 + g % 4]",
                "birth_date": "'1980-01-01'",
            },
            "",
        ),
        (
            "healthcare_observations",
            rows * 2,
            {
                "id": "'OBS-' || g",
                "patient_id": f"'PAT-' || (1 + g % {patients})",
                "loinc_code": "'8867-4'",
                "display_name": "'Heart rate'",
                "value_quantity": "(60 + g % 40)::numeric(10, 2)",
                "unit": "'/min'",
                "effective_date_time": "'2026-01-01T00:00:00Z'",
            },
            "",
        ),
        (
            "healthcare_appointments",
            rows,
            {
                "id": "'APT-' || g",
                "patient_id": f"'PAT-' || (1 + g % {patients})",
                "practitioner_ref": "'Practitioner/' || g % 50",
                "start_time": "'2026-01-01T09:00:00Z'",
                "end_time": "'2026-01-01T09:30:00Z'",
            },
            "",
        ),
        (
            "fintech_accounts",
            accounts,
            {
                "account_id": "'ACC-' || g",
                "iban": "'GB00TEST' || lpad(g::text, 14, '0')",
                "bic_swift": "'TESTGB2L'",
                "account_holder": "'Holder ' || g",
                "email": "'holder' || g || '@example.test'",
            },
            "",
        ),
        (
            "fintech_transactions",
            rows * 2,
            {
                "transaction_id": "'TRX-' || g",
                "source_account_id": f"'ACC-' || (1 + g % {accounts})",
                "destination_account_id": f"'ACC-' || (1 + (g + 1) % {accounts})",
                "amount": "(1 + g % 1000)::numeric(14, 2)",
            },
            "",
        ),
    ]


def _seed(conn) -> dict:
    """Bulk-load every recipe table; return {table: row count} including flights."""
    inspector = inspect(conn)
    for table, count, columns, join in _volume_recipes(ROWS):
        assert inspector.has_table(table), (
            f"volume seed: table {table} does not exist at revision {PREVIOUS}; "
            "update _volume_recipes in this file"
        )
        required = {
            c["name"]
            for c in inspector.get_columns(table)
            if not c["nullable"] and c.get("default") is None and not c.get("autoincrement")
        }
        missing = sorted(required - set(columns))
        assert not missing, (
            f"volume seed: {table} has required columns without a recipe: {missing}; "
            "update _volume_recipes in this file"
        )
        names = ", ".join(columns)
        values = ", ".join(columns.values())
        conn.execute(
            text(
                f"INSERT INTO {table} ({names}) SELECT {values} "  # noqa: S608 - fixed test SQL
                f"FROM generate_series(1, {int(count)}) AS g {join}"
            )
        )
    conn.execute(text("ANALYZE"))
    return _row_counts(conn)


def _row_counts(conn) -> dict:
    tables = [recipe[0] for recipe in _volume_recipes(ROWS)] + ["flights"]
    return {
        table: conn.execute(text(f"SELECT count(*) FROM {table}")).scalar()  # noqa: S608
        for table in tables
    }


def _admin_engine():
    return create_engine(make_url(settings.database_url), isolation_level="AUTOCOMMIT")


def _url_for(name: str) -> str:
    return make_url(settings.database_url).set(database=name).render_as_string(hide_password=False)


def _alembic_config() -> Config:
    """Config without an ini file, so env.py does not reconfigure pytest logging."""
    config = Config()
    config.set_main_option("script_location", str(MIGRATIONS_DIR))
    return config


def _revision(url: str) -> list:
    engine = create_engine(url)
    try:
        with engine.connect() as conn:
            return [r[0] for r in conn.execute(text("SELECT version_num FROM alembic_version"))]
    finally:
        engine.dispose()


class _LockRecorder:
    """Records the locks the migration transaction holds when it commits.

    PostgreSQL keeps every lock until the end of the transaction, so the locks
    held at COMMIT are all the locks the upgrade took, each held for the whole
    upgrade. SQLAlchemy's ``commit`` event fires just before COMMIT is sent;
    the listener reads pg_locks for its own backend on the raw driver
    connection (no SQLAlchemy transaction state is touched).
    """

    _SQL = (
        "SELECT c.relname, l.mode FROM pg_locks l JOIN pg_class c ON c.oid = l.relation "
        "WHERE l.pid = pg_backend_pid() AND l.granted AND c.relkind = 'r'"
    )

    def __init__(self, database: str):
        self.database = database
        self.locks: set = set()

    def _on_commit(self, conn):
        if conn.engine.url.database != self.database:
            return
        with conn.connection.dbapi_connection.cursor() as cursor:
            cursor.execute(self._SQL)
            self.locks.update((table, mode) for table, mode in cursor.fetchall())

    def access_exclusive(self) -> list:
        return sorted(t for t, mode in self.locks if mode == "AccessExclusiveLock")

    def __enter__(self):
        event.listen(Engine, "commit", self._on_commit)
        return self

    def __exit__(self, *exc):
        event.remove(Engine, "commit", self._on_commit)


@contextmanager
def _timed():
    result = {}
    started = time.perf_counter()
    yield result
    result["seconds"] = time.perf_counter() - started


if _scratch_database_allowed():
    _, SCRIPT = load_script_directory()
    HEAD = SCRIPT.get_current_head()
    PREVIOUS = SCRIPT.get_revision(HEAD).down_revision

    @pytest.fixture(scope="module")
    def seeded_template():
        """A database at PREVIOUS with realistic volume, used as a template."""
        assert _scratch_database_allowed(), "refusing to create a scratch database on a non-local server"
        assert isinstance(PREVIOUS, str), f"head {HEAD} must have exactly one parent, got {PREVIOUS!r}"
        name = f"{make_url(settings.database_url).database}_voltpl_{uuid.uuid4().hex[:8]}"
        admin = _admin_engine()
        with admin.connect() as conn:
            conn.execute(text(f'CREATE DATABASE "{name}"'))
        url = _url_for(name)
        try:
            with pytest.MonkeyPatch.context() as mp:
                mp.setattr(settings, "database_url", url)  # migrations/env.py reads settings
                command.upgrade(_alembic_config(), PREVIOUS)
            engine = create_engine(url)
            try:
                with engine.begin() as conn:
                    counts = _seed(conn)
            finally:
                engine.dispose()
            yield name, counts
        finally:
            with admin.connect() as conn:
                conn.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
            admin.dispose()

    @pytest.fixture()
    def volume_database(seeded_template):
        """A fresh copy of the seeded template (CREATE DATABASE ... TEMPLATE is a file copy)."""
        template, counts = seeded_template
        name = f"{make_url(settings.database_url).database}_vol_{uuid.uuid4().hex[:8]}"
        admin = _admin_engine()
        with admin.connect() as conn:
            conn.execute(text(f'CREATE DATABASE "{name}" TEMPLATE "{template}"'))
        try:
            yield _url_for(name), counts
        finally:
            with admin.connect() as conn:
                conn.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
            admin.dispose()

    def _counts(url: str) -> dict:
        engine = create_engine(url)
        try:
            with engine.connect() as conn:
                return _row_counts(conn)
        finally:
            engine.dispose()

    def _guarded_upgrade(url: str, record_property, label: str) -> float:
        with _LockRecorder(make_url(url).database) as recorder, _timed() as timing:
            assert upgrade_with_guards(
                url, lock_timeout=LOCK_TIMEOUT, statement_timeout=STATEMENT_TIMEOUT, log=lambda _l: None
            ) == HEAD
        seconds = timing["seconds"]
        exclusive = recorder.access_exclusive()
        # The probe must have seen the migration transaction: it always writes alembic_version.
        assert ("alembic_version", "RowExclusiveLock") in recorder.locks, recorder.locks
        record_property(f"{label}_seconds", round(seconds, 3))
        record_property(f"{label}_access_exclusive_tables", ",".join(exclusive))
        print(
            f"[migration-volume] {label}: {PREVIOUS} -> {HEAD} in {seconds:.2f}s "
            f"(budget {BUDGET_SECONDS:g}s); held ACCESS EXCLUSIVE (blocks reads and writes) "
            f"on: {', '.join(exclusive) or 'none'}"
        )
        return seconds

    def test_seed_reaches_realistic_volume(volume_database):
        url, counts = volume_database
        assert _revision(url) == [PREVIOUS]
        assert counts["flights"] > 0
        for table, count, _columns, _join in _volume_recipes(ROWS):
            assert counts[table] == count, f"{table}: seeded {counts[table]} rows, expected {count}"
        assert sum(counts.values()) >= ROWS * 10

    def test_upgrade_to_head_at_volume_stays_under_budget(volume_database, record_property):
        url, seeded = volume_database
        seconds = _guarded_upgrade(url, record_property, "upgrade")
        assert seconds < BUDGET_SECONDS, (
            f"upgrade {PREVIOUS} -> {HEAD} took {seconds:.1f}s at volume, budget {BUDGET_SECONDS:g}s; "
            "every table it locks is blocked for that long in production"
        )
        assert _revision(url) == [HEAD]
        assert _counts(url) == seeded, "the upgrade must not lose or add rows"

    def test_downgrade_and_reupgrade_at_volume(volume_database, record_property, monkeypatch):
        url, seeded = volume_database
        _guarded_upgrade(url, record_property, "upgrade")

        # Alembic's env.py opens its own connection; libpq applies PGOPTIONS
        # to it, so the downgrade runs under the same timeouts.
        monkeypatch.setattr(settings, "database_url", url)
        monkeypatch.setenv(
            "PGOPTIONS", f"-c lock_timeout={LOCK_TIMEOUT} -c statement_timeout={STATEMENT_TIMEOUT}"
        )
        with _timed() as timing:
            command.downgrade(_alembic_config(), PREVIOUS)
        record_property("downgrade_seconds", round(timing["seconds"], 3))
        assert timing["seconds"] < BUDGET_SECONDS, (
            f"downgrade {HEAD} -> {PREVIOUS} took {timing['seconds']:.1f}s at volume, "
            f"budget {BUDGET_SECONDS:g}s"
        )
        assert _revision(url) == [PREVIOUS]
        assert _counts(url) == seeded, "the downgrade must not lose or add rows"

        monkeypatch.delenv("PGOPTIONS")
        seconds = _guarded_upgrade(url, record_property, "reupgrade")
        assert seconds < BUDGET_SECONDS
        assert _revision(url) == [HEAD]
        assert _counts(url) == seeded, "the re-upgrade must not lose or add rows"

    def test_downgrade_runs_under_the_timeouts(volume_database, monkeypatch):
        """PGOPTIONS really reaches Alembic's connection (else the budget above is unguarded)."""
        url, _ = volume_database
        monkeypatch.setattr(settings, "database_url", url)
        monkeypatch.setenv("PGOPTIONS", "-c statement_timeout=4321ms")
        from sqlalchemy import engine_from_config, pool

        engine = engine_from_config({"sqlalchemy.url": url}, prefix="sqlalchemy.", poolclass=pool.NullPool)
        try:
            with engine.connect() as conn:
                assert conn.execute(text("SHOW statement_timeout")).scalar() == "4321ms"
        finally:
            engine.dispose()
