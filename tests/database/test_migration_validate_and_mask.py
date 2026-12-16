"""Migration a2b3c4d5e6f7: validate NOT VALID constraints and mask stored phones.

It runs at the next production deploy (backend/vercel_migrate.py, one
transaction) and must never fail it because of old data:

* a constraint that old rows break stays NOT VALID (SAVEPOINT rolled back) and
  every other one is validated;
* stored phones are masked idempotently; already-masked rows are not rewritten
  and a second run changes 0 rows;
* no log line or printed line ever holds a phone number.

PostgreSQL runs on a scratch database next to the test database (CI). On
SQLite the migration only logs that it skipped, which is checked instead.
"""

import json
import logging
import os
import re
import subprocess
import sys
import uuid
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from app.core.config import settings
from app.db.database import engine as app_engine

ROOT = Path(__file__).resolve().parents[2]
MIGRATIONS_DIR = ROOT / "backend" / "migrations"
BEFORE = "f6a7b8c9d0e1"
REVISION = "a2b3c4d5e6f7"
BAD_CHECK = "ck_ecommerce_products_stock_non_negative"
LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}

RAW_PATIENT_PHONE = "+1 (555) 010-1234"
RAW_SHIP_PHONE = "555-867-5309"
RAW_SHIP_MOBILE = "07700 900461"
RAW_DIGITS = ("15550101234", "5558675309", "07700900461")
PHONE_LIKE = re.compile(r"[\d(+][\d\s().+-]{5,}\d")


@pytest.fixture()
def scratch_url(monkeypatch, tmp_path):
    """Empty database for one test; Alembic's env.py reads settings.database_url."""
    if app_engine.dialect.name != "postgresql":
        url = f"sqlite:///{tmp_path / 'scratch.db'}"
        monkeypatch.setattr(settings, "database_url", url)
        yield url
        return
    base_url = make_url(settings.database_url)
    assert (base_url.host or "localhost") in LOCAL_HOSTS | {
        h.strip() for h in os.environ.get("MIGRATION_ROUNDTRIP_ALLOWED_HOSTS", "").split(",") if h.strip()
    }, "refusing to create a scratch database on a non-local server"
    assert settings.environment.lower() not in {"production", "prod"}
    name = f"{base_url.database}_valmask_{uuid.uuid4().hex[:8]}"
    admin = create_engine(base_url, isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(text(f'CREATE DATABASE "{name}"'))
    url = base_url.set(database=name).render_as_string(hide_password=False)
    monkeypatch.setattr(settings, "database_url", url)
    try:
        yield url
    finally:
        with admin.connect() as conn:
            conn.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
        admin.dispose()


@pytest.fixture()
def alembic_config():
    config = Config()
    config.set_main_option("script_location", str(MIGRATIONS_DIR))
    return config


def _seed_old_rows(conn) -> None:
    """Rows written before the masking and before the CHECK existed."""
    # An old oversold product: re-create the NOT VALID state around it.
    conn.execute(text(f"ALTER TABLE ecommerce_products DROP CONSTRAINT {BAD_CHECK}"))
    conn.execute(
        text(
            "INSERT INTO ecommerce_products (sku, name, category, price, stock_quantity, weight_kg, is_active) "
            "VALUES ('SKU-OLD-NEG', 'Oversold', 'test', 5, -2, 0.5, true)"
        )
    )
    conn.execute(
        text(f"ALTER TABLE ecommerce_products ADD CONSTRAINT {BAD_CHECK} CHECK (stock_quantity >= 0) NOT VALID")
    )
    patient = text(
        "INSERT INTO healthcare_patients (id, family_name, given_names, gender, birth_date, phone_masked) "
        "VALUES (:id, 'Old', '[\"Row\"]', 'unknown', '1980-01-01', :phone)"
    )
    conn.execute(patient, {"id": "MRN-OLD-RAW", "phone": RAW_PATIENT_PHONE})
    conn.execute(patient, {"id": "MRN-OLD-MASKED", "phone": "***-***-9876"})
    conn.execute(patient, {"id": "MRN-OLD-NONE", "phone": None})
    order = text(
        "INSERT INTO ecommerce_orders (order_id, customer_id, customer_email, items, subtotal, total_amount, "
        "shipping_address, payment_transaction_id) VALUES (:id, 'C1', 'c1@example.com', '[]', 10, 10, "
        ":address, :txn)"
    )
    conn.execute(
        order,
        {
            "id": "ORD-OLD-RAW",
            "txn": "TXN-1",
            "address": json.dumps({"city": "Leeds", "phone": RAW_SHIP_PHONE, "mobile": RAW_SHIP_MOBILE}),
        },
    )
    conn.execute(
        order,
        {
            "id": "ORD-OLD-MASKED",
            "txn": "TXN-2",
            "address": json.dumps({"city": "York", "phone": "***-***-4242"}),
        },
    )
    conn.execute(order, {"id": "ORD-NO-PHONE", "txn": "TXN-3", "address": json.dumps({"city": "Hull"})})


def _xmin(conn, table: str, pk: str, value: str) -> str:
    return conn.execute(text(f"SELECT xmin::text FROM {table} WHERE {pk} = :v"), {"v": value}).scalar_one()


def _unvalidated(conn) -> list[str]:
    return list(
        conn.execute(
            text(
                "SELECT c.conname FROM pg_constraint c JOIN pg_namespace n ON n.oid = c.connamespace "
                "WHERE n.nspname = 'public' AND NOT c.convalidated ORDER BY c.conname"
            )
        ).scalars()
    )


def _assert_no_phone_digits(*outputs: str) -> None:
    joined = "\n".join(outputs)
    for raw in (RAW_PATIENT_PHONE, RAW_SHIP_PHONE, RAW_SHIP_MOBILE):
        assert raw not in joined
    for match in PHONE_LIKE.finditer(joined):
        digits = re.sub(r"\D", "", match.group())
        assert not any(raw[-7:] in digits for raw in RAW_DIGITS), "a phone number reached the migration output"


def test_postgres_validates_clean_constraints_keeps_the_broken_one_and_masks_phones(
    scratch_url, alembic_config, caplog, capsys
):
    caplog.set_level(logging.INFO, logger="alembic.runtime.migration")
    command.upgrade(alembic_config, BEFORE)
    if app_engine.dialect.name != "postgresql":
        command.upgrade(alembic_config, REVISION)
        assert "is not PostgreSQL, skipped" in caplog.text + capsys.readouterr().out
        return

    engine = create_engine(scratch_url)
    try:
        with engine.begin() as conn:
            _seed_old_rows(conn)
            before = _unvalidated(conn)
            masked_xmin = {
                "patient": _xmin(conn, "healthcare_patients", "id", "MRN-OLD-MASKED"),
                "order": _xmin(conn, "ecommerce_orders", "order_id", "ORD-OLD-MASKED"),
                "no_phone": _xmin(conn, "ecommerce_orders", "order_id", "ORD-NO-PHONE"),
            }
        assert BAD_CHECK in before and len(before) > 10

        command.upgrade(alembic_config, REVISION)  # must not raise on the old bad row
        first = caplog.text + capsys.readouterr().out

        with engine.connect() as conn:
            # (a) only the broken constraint is left NOT VALID; the bad row is kept.
            assert _unvalidated(conn) == [BAD_CHECK]
            assert (
                conn.execute(
                    text("SELECT stock_quantity FROM ecommerce_products WHERE sku = 'SKU-OLD-NEG'")
                ).scalar_one()
                == -2
            )
            # (b) raw phones masked, other keys kept, masked rows not rewritten.
            phones = dict(conn.execute(text("SELECT id, phone_masked FROM healthcare_patients")).all())
            assert phones == {
                "MRN-OLD-RAW": "***-***-1234",
                "MRN-OLD-MASKED": "***-***-9876",
                "MRN-OLD-NONE": None,
            }
            addresses = {
                k: json.loads(v) if isinstance(v, str) else v
                for k, v in conn.execute(text("SELECT order_id, shipping_address FROM ecommerce_orders")).all()
            }
            assert addresses["ORD-OLD-RAW"] == {"city": "Leeds", "phone": "***-***-5309", "mobile": "***-***-0461"}
            assert addresses["ORD-OLD-MASKED"] == {"city": "York", "phone": "***-***-4242"}
            assert addresses["ORD-NO-PHONE"] == {"city": "Hull"}
            assert _xmin(conn, "healthcare_patients", "id", "MRN-OLD-MASKED") == masked_xmin["patient"]
            assert _xmin(conn, "ecommerce_orders", "order_id", "ORD-OLD-MASKED") == masked_xmin["order"]
            assert _xmin(conn, "ecommerce_orders", "order_id", "ORD-NO-PHONE") == masked_xmin["no_phone"]

        assert f"{BAD_CHECK} on ecommerce_products left unvalidated" in first
        assert f"{len(before) - 1} validated, 1 left unvalidated: {BAD_CHECK}" in first
        assert "healthcare_patients.phone_masked rows scanned=2, rows changed=1" in first
        assert "ecommerce_orders.shipping_address rows scanned=3, rows changed=1" in first
        # (c) no row values: neither phone digits nor the bad row's data.
        _assert_no_phone_digits(first)
        assert "SKU-OLD-NEG" not in first and "(-2)" not in first

        # Second run (downgrade is a no-op): nothing left to change.
        caplog.clear()
        command.downgrade(alembic_config, BEFORE)
        command.upgrade(alembic_config, REVISION)
        second = caplog.text + capsys.readouterr().out
        assert "healthcare_patients.phone_masked rows scanned=2, rows changed=0" in second
        assert "ecommerce_orders.shipping_address rows scanned=3, rows changed=0" in second
        assert f"0 validated, 1 left unvalidated: {BAD_CHECK}" in second
        _assert_no_phone_digits(second)
    finally:
        engine.dispose()


def test_postgres_deploy_path_prints_counts_without_phones(scratch_url, alembic_config, capsys):
    """Through vercel_migrate.upgrade_with_guards: one transaction, lock and timeouts on."""
    command.upgrade(alembic_config, BEFORE)
    if app_engine.dialect.name != "postgresql":
        assert make_url(scratch_url).get_backend_name() == "sqlite"
        return
    from vercel_migrate import load_script_directory, upgrade_with_guards

    engine = create_engine(scratch_url)
    try:
        with engine.begin() as conn:
            _seed_old_rows(conn)
        lines: list[str] = []
        # The deploy path always goes to head, which later revisions move past REVISION.
        assert upgrade_with_guards(scratch_url, log=lines.append) == load_script_directory()[1].get_current_head()
        with engine.connect() as conn:
            assert _unvalidated(conn) == [BAD_CHECK]
            assert (
                conn.execute(text("SELECT phone_masked FROM healthcare_patients WHERE id = 'MRN-OLD-RAW'")).scalar_one()
                == "***-***-1234"
            )
    finally:
        engine.dispose()
    out = "\n".join(lines) + capsys.readouterr().out
    _assert_no_phone_digits(out)


def test_migration_imports_in_the_vercel_build_layout():
    """vercel_migrate.py runs from backend/ with only backend/ on sys.path."""
    probe = (
        "import sys; sys.path.insert(0, '.'); import vercel_migrate; "
        "_, script = vercel_migrate.load_script_directory(); "
        f"m = script.get_revision('{REVISION}').module; "
        "print(m.down_revision, m.mask_phone('555 010 1234'))"
    )
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    result = subprocess.run(
        [sys.executable, "-I", "-c", probe], cwd=ROOT / "backend", env=env, capture_output=True, text=True
    )
    assert result.returncode == 0, result.stderr[-2000:]
    assert result.stdout.split() == [BEFORE, "***-***-1234"]


def test_downgrade_is_a_documented_no_op():
    source = (MIGRATIONS_DIR / "versions" / f"{REVISION}_validate_constraints_and_mask_stored_phones.py").read_text()
    body = source.split("def downgrade() -> None:", 1)[1]
    assert "irreversible" in body
    assert [line.strip() for line in body.splitlines() if line.strip() and not line.strip().startswith("#")] == ["pass"]
