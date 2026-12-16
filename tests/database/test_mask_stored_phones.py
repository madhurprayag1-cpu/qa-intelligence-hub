"""scripts/db/mask_stored_phones.py: dry-run-by-default masking of phones stored in full.

On PostgreSQL (the suite's DATABASE_URL, as in CI) every test works in its own
throw-away schema, so counts are exact and no other test's rows are touched.
Without DATABASE_URL the same tests run on a temporary SQLite file.
"""

import importlib.util
import os
import secrets
import sys
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from app.db.database import Base
from app.models.ecommerce import EcomOrderModel
from app.models.healthcare import HealthcarePatientModel
from app.models.user import UserModel

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "db" / "mask_stored_phones.py"
_spec = importlib.util.spec_from_file_location("mask_stored_phones", SCRIPT)
masker = importlib.util.module_from_spec(_spec)
sys.modules["mask_stored_phones"] = masker  # dataclasses resolve annotations through sys.modules
_spec.loader.exec_module(masker)

# users first: owner_user_id on both tables is a foreign key to users.id.
TABLES = [UserModel.__table__, HealthcarePatientModel.__table__, EcomOrderModel.__table__]

# Full numbers seeded below; none of them may ever show up in the script's output.
RAW = ["+1 555 010 1111", "5550102222", "12", "+30 210 000 4444", "555-010-5555", "(555) 010 6666"]

PATIENT_PHONES = {
    "P1": "+1 555 010 1111",  # raw
    "P2": "5550102222",  # raw
    "P3": "***-***-3333",  # already masked
    "P4": None,  # no phone
    "P5": "12",  # raw, fewer than 4 digits -> ***-***-0000
}
ORDER_ADDRESSES = {
    "ORD-1": {"city": "Athens", "phone": "+30 210 000 4444", "mobile": "555-010-5555"},  # 2 raw
    "ORD-2": {"city": "NYC", "phone": "***-***-7777"},  # already masked
    "ORD-3": {"city": "NYC", "postal_code": "10001"},  # no phone key
    "ORD-4": {"tel": "(555) 010 6666", "street": "1 Main St"},  # 1 raw
}


def _seed(engine):
    with engine.begin() as conn:
        for mrn, phone in PATIENT_PHONES.items():
            conn.execute(
                HealthcarePatientModel.__table__.insert().values(
                    id=mrn,
                    family_name="Phone",
                    given_names=["Pat"],
                    gender="unknown",
                    birth_date="1990-01-01",
                    phone_masked=phone,
                    active=True,
                )
            )
        for n, (order_id, address) in enumerate(ORDER_ADDRESSES.items()):
            conn.execute(
                EcomOrderModel.__table__.insert().values(
                    order_id=order_id,
                    customer_id="C",
                    customer_email="c@example.test",
                    items=[],
                    status="PAYMENT_AUTHORIZED",
                    subtotal=Decimal("1.00"),
                    total_amount=Decimal("1.00"),
                    shipping_tier="STANDARD",
                    shipping_address=address,
                    payment_transaction_id=f"TX-PHONE-{n}",
                )
            )


@pytest.fixture
def db_url(tmp_path):
    """A database holding only the two target tables, seeded with the rows above."""
    suite_url = os.environ.get("DATABASE_URL")
    if suite_url and make_url(suite_url).get_backend_name() == "postgresql":
        schema = f"mask_phones_{secrets.token_hex(4)}"
        admin = create_engine(suite_url)
        with admin.begin() as conn:
            conn.execute(text(f"CREATE SCHEMA {schema}"))
        url = make_url(suite_url).update_query_dict({"options": f"-csearch_path={schema}"})
        url = url.render_as_string(hide_password=False)
        try:
            engine = create_engine(url)
            Base.metadata.create_all(engine, tables=TABLES)
            _seed(engine)
            engine.dispose()
            yield url
        finally:
            with admin.begin() as conn:
                conn.execute(text(f"DROP SCHEMA {schema} CASCADE"))
            admin.dispose()
    else:
        url = f"sqlite:///{tmp_path / 'phones.db'}"
        engine = create_engine(url)
        Base.metadata.create_all(engine, tables=TABLES)
        _seed(engine)
        engine.dispose()
        yield url


def _stored(url):
    engine = create_engine(url)
    try:
        with engine.connect() as conn:
            patients = dict(conn.execute(text("SELECT id, phone_masked FROM healthcare_patients")).all())
            orders = {
                row[0]: masker._load_json(row[1])
                for row in conn.execute(text("SELECT order_id, shipping_address FROM ecommerce_orders"))
            }
        return patients, orders
    finally:
        engine.dispose()


def _run(*args, url):
    return masker.main([*args, "--database-url", url], environ={})


def _assert_nothing_private(out, url):
    for raw in RAW:
        assert raw not in out
    for digits in ("1111", "2222", "4444", "5555", "6666"):
        assert digits not in out
    assert url not in out


def test_dry_run_counts_per_column_and_changes_nothing(db_url, capsys):
    before = _stored(db_url)
    assert _run(url=db_url) == masker.EXIT_OK
    out = capsys.readouterr().out
    assert "dry run" in out
    assert "healthcare_patients.phone_masked (patient phone): 3 values not masked yet, in 3 rows" in out
    assert "ecommerce_orders.shipping_address (shipping address phone keys): 3 values not masked yet, in 2 rows" in out
    assert "telecom_subscribers.msisdn" in out and "kept in full" in out
    _assert_nothing_private(out, db_url)
    assert _stored(db_url) == before


def test_explicit_dry_run_flag_is_the_default(db_url, capsys):
    assert _run("--dry-run", url=db_url) == masker.EXIT_OK
    assert "3 values not masked yet, in 3 rows" in capsys.readouterr().out


def test_apply_masks_in_batches_and_a_second_run_finds_nothing(db_url, capsys):
    assert _run("--apply", "--batch-size", "2", url=db_url) == masker.EXIT_OK
    out = capsys.readouterr().out
    assert "healthcare_patients.phone_masked (patient phone): 3 values masked in 3 rows" in out
    assert "ecommerce_orders.shipping_address (shipping address phone keys): 3 values masked in 2 rows" in out
    _assert_nothing_private(out, db_url)

    patients, orders = _stored(db_url)
    assert patients == {
        "P1": "***-***-1111",
        "P2": "***-***-2222",
        "P3": "***-***-3333",
        "P4": None,
        "P5": "***-***-0000",
    }
    assert orders == {
        "ORD-1": {"city": "Athens", "phone": "***-***-4444", "mobile": "***-***-5555"},
        "ORD-2": {"city": "NYC", "phone": "***-***-7777"},
        "ORD-3": {"city": "NYC", "postal_code": "10001"},
        "ORD-4": {"tel": "***-***-6666", "street": "1 Main St"},
    }

    # Idempotent: nothing left to count or mask.
    assert _run(url=db_url) == masker.EXIT_OK
    out = capsys.readouterr().out
    assert out.count("0 values not masked yet, in 0 rows") == 2
    assert _run("--apply", url=db_url) == masker.EXIT_OK
    assert capsys.readouterr().out.count("0 values masked in 0 rows") == 2
    assert _stored(db_url) == (patients, orders)


def test_missing_table_is_skipped(tmp_path, capsys):
    url = f"sqlite:///{tmp_path / 'empty.db'}"
    engine = create_engine(url)
    Base.metadata.create_all(engine, tables=[HealthcarePatientModel.__table__])
    engine.dispose()
    assert _run("--apply", url=url) == masker.EXIT_OK
    assert "ecommerce_orders.shipping_address (shipping address phone keys): table or column not found, skipped" in (
        capsys.readouterr().out
    )


def test_bad_arguments_are_errors(capsys):
    assert masker.main([], environ={}) == masker.EXIT_ERROR
    assert "No database URL" in capsys.readouterr().err
    assert masker.main(["--apply", "--dry-run", "--database-url", "sqlite://"], environ={}) == masker.EXIT_ERROR
    assert masker.main(["--batch-size", "0", "--database-url", "sqlite://"], environ={}) == masker.EXIT_ERROR
    assert masker.resolve_url(None, {"DATABASE_URL": "b"}) == "b"
    assert masker.resolve_url("c", {"DATABASE_URL": "b"}) == "c"


def test_apply_on_a_remote_server_needs_the_host_typed_out(capsys):
    remote = "postgresql+psycopg://user:secret@db.example.com/prod"
    assert masker.main(["--apply", "--database-url", remote], environ={}) == masker.EXIT_ERROR
    err = capsys.readouterr().err
    assert "--confirm-host" in err and "secret" not in err
    assert masker.apply_refusal(remote, "other.example.com")
    assert masker.apply_refusal(remote, "db.example.com") is None
    assert masker.apply_refusal("postgresql+psycopg://qa@localhost:5499/qa", None) is None
