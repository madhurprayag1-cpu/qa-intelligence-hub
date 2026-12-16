"""Timestamps work the same on ``timestamp`` and ``timestamptz`` columns (roadmap P2-7, phase 1).

Production runs the nightly migrations before it promotes the new code, so
when the revision that turns the naive timestamp columns into ``timestamptz``
runs, the code already live keeps serving the converted schema for a few
minutes. That code must therefore give identical answers on both schemas.

These tests build one scratch PostgreSQL database at head, whose default
session time zone is deliberately not UTC (Asia/Kolkata, +05:30), load rows
with known UTC timestamps, and run the same API calls with every naive
timestamp column as ``timestamp`` and again converted to ``timestamptz``
(``USING col AT TIME ZONE 'UTC'``, the conversion the phase 2 revision uses).
They check that:

* every stored timestamp the API returns is the same naive ISO 8601 text as
  today (``2026-03-04T05:06:07.123456``: no offset, no ``Z``) on both schemas,
  and whole response bodies are byte-identical across the two schemas;
* the driver really returns aware values on the converted schema (so the
  aware path is exercised) and naive ones on the current schema;
* values the app writes (column defaults, ``resolved_at``) are the current
  UTC instant on both schemas although the server's default zone is +05:30,
  because every app transaction pins its session to UTC;
* a day search selects flights by their UTC date on both schemas;
* re-running the flight seed inserts nothing on both schemas (it compares
  stored departures with its own naive UTC times).

Like the other scratch-database tests they only exist on a local/CI
PostgreSQL server; elsewhere they are not defined (never skipped), and a guard
test makes sure CI's PostgreSQL job defines them.
"""

from __future__ import annotations

import os
import re
import uuid
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from decimal import Decimal

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import sessionmaker

from app.core.config import settings
from app.core.timeutil import to_aware, utc_now
from app.db.database import engine_kwargs, get_db, install_transaction_timeouts, transaction_settings
from app.main import app
from tests.conftest import auth_headers
from tests.database.test_migration_roundtrip import MIGRATIONS_DIR, _scratch_database_allowed

# Every timestamp column the models declare without a time zone (head c4d5e6f7a8b9).
NAIVE_TIMESTAMP_COLUMNS = (
    ("airlines", "created_at"),
    ("airports", "created_at"),
    ("bookings", "created_at"),
    ("ecommerce_orders", "created_at"),
    ("ecommerce_products", "created_at"),
    ("ecommerce_returns", "created_at"),
    ("fintech_accounts", "created_at"),
    ("fintech_transactions", "created_at"),
    ("flights", "arrival_time"),
    ("flights", "created_at"),
    ("flights", "departure_time"),
    ("healthcare_appointments", "created_at"),
    ("healthcare_observations", "created_at"),
    ("healthcare_patients", "created_at"),
    ("payments", "created_at"),
    ("payments", "updated_at"),
    ("production_incidents", "created_at"),
    ("production_incidents", "resolved_at"),
    ("production_observations", "created_at"),
    ("quality_gate_runs", "created_at"),
    ("rag_document_chunks", "created_at"),
    ("requirement_traces", "created_at"),
    ("requirement_traces", "updated_at"),
    ("telecom_cdrs", "created_at"),
    ("telecom_subscribers", "created_at"),
)

SERVER_TIME_ZONE = "Asia/Kolkata"
STAMP = datetime(2026, 3, 4, 5, 6, 7, 123456)  # naive UTC, with microseconds
STAMP_TEXT = "2026-03-04T05:06:07.123456"
RESOLVED = datetime(2026, 3, 5, 23, 59, 59)  # whole seconds: no fraction in the text
RESOLVED_TEXT = "2026-03-05T23:59:59"
# 00:30 UTC on 15 June is 06:00 on 15 June in Kolkata; 23:45 UTC is 05:15 on 16 June there.
EARLY_DEPARTURE = datetime(2030, 6, 15, 0, 30)
LATE_DEPARTURE = datetime(2030, 6, 15, 23, 45)
LATE_ARRIVAL = datetime(2030, 6, 16, 2, 0, 0, 250000)
NAIVE_TEXT = re.compile(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d{6})?$")

PASSENGER_ID = 101
MSISDN = "+15550007001"
SCHEMAS = ("timestamp", "timestamptz")


def test_dual_schema_tests_are_defined_on_ci_postgres():
    """CI's backend job runs on a local PostgreSQL: the dual-schema tests must exist there."""
    on_ci_postgres = (
        os.environ.get("CI") == "true" and make_url(settings.database_url).get_backend_name() == "postgresql"
    )
    defined = "test_stored_timestamps_keep_todays_api_text" in globals()
    assert defined == _scratch_database_allowed()
    if on_ci_postgres:
        assert defined, "CI runs on PostgreSQL but the timestamp dual-schema tests are not defined"


def convert_columns(conn, to: str) -> None:
    """Turn every naive timestamp column into ``to`` (timestamp or timestamptz), keeping the UTC instant."""
    current = dict(
        conn.execute(
            text(
                "SELECT table_name || '.' || column_name, data_type FROM information_schema.columns "
                "WHERE table_schema = 'public' AND data_type LIKE 'timestamp%'"
            )
        ).all()
    )
    for table, column in NAIVE_TIMESTAMP_COLUMNS:
        is_tz = current[f"{table}.{column}"] == "timestamp with time zone"
        if to == "timestamptz" and not is_tz:
            conn.execute(
                text(f"ALTER TABLE {table} ALTER COLUMN {column} TYPE timestamptz USING {column} AT TIME ZONE 'UTC'")
            )
        elif to == "timestamp" and is_tz:
            conn.execute(
                text(f"ALTER TABLE {table} ALTER COLUMN {column} TYPE timestamp USING {column} AT TIME ZONE 'UTC'")
            )


if _scratch_database_allowed():
    from app.models.airline import Airline
    from app.models.airport import Airport
    from app.models.booking import Booking
    from app.models.ecommerce import EcomOrderModel
    from app.models.fintech import FinTechAccountModel, FinTechTransactionModel
    from app.models.flight import Flight
    from app.models.lifecycle import ProductionIncidentModel, RequirementTraceModel
    from app.models.quality_gate_run import QualityGateRunModel
    from app.models.telecom import TelecomCDRModel, TelecomSubscriberModel
    from app.routers import telecom as telecom_router

    @pytest.fixture(scope="module")
    def scratch():
        """A database at head, with a +05:30 default time zone and known rows; dropped afterwards."""
        base_url = make_url(settings.database_url)
        name = f"{base_url.database}_tz_{uuid.uuid4().hex[:8]}"
        admin = create_engine(base_url, isolation_level="AUTOCOMMIT")
        with admin.connect() as conn:
            conn.execute(text(f'CREATE DATABASE "{name}"'))
            conn.execute(text(f"ALTER DATABASE \"{name}\" SET timezone TO '{SERVER_TIME_ZONE}'"))
        url = base_url.set(database=name).render_as_string(hide_password=False)
        app_engine = None
        try:
            config = Config()
            config.set_main_option("script_location", str(MIGRATIONS_DIR))
            with pytest.MonkeyPatch.context() as mp:
                mp.setattr(settings, "database_url", url)  # Alembic's env.py reads it
                command.upgrade(config, "head")
            # The app's engine set-up, as app.db.database builds it.
            app_engine = create_engine(url, **engine_kwargs(url, env={}))
            install_transaction_timeouts(app_engine, transaction_settings(url))
            factory = sessionmaker(bind=app_engine, autoflush=False, autocommit=False)
            ids = _load_rows(factory)
            yield {"url": url, "engine": app_engine, "factory": factory, "ids": ids}
        finally:
            if app_engine is not None:
                app_engine.dispose()
            with admin.connect() as conn:
                conn.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
            admin.dispose()

    def _load_rows(factory) -> dict:
        with factory() as db:
            airline = db.query(Airline).order_by(Airline.id).first()
            origin = Airport(
                code="TZA", name="Zone A", city="Zone A", country="Testland", timezone="Asia/Kolkata", created_at=STAMP
            )
            dest = Airport(
                code="TZB", name="Zone B", city="Zone B", country="Testland", timezone="Asia/Kolkata", created_at=STAMP
            )
            db.add_all([origin, dest])
            db.flush()
            early = Flight(
                flight_number="TZ001",
                airline_id=airline.id,
                origin_id=origin.id,
                destination_id=dest.id,
                departure_time=EARLY_DEPARTURE,
                arrival_time=EARLY_DEPARTURE + timedelta(hours=2),
                duration_minutes=120,
                total_seats=100,
                available_seats=100,
                base_price=Decimal("99.00"),
                created_at=STAMP,
            )
            late = Flight(
                flight_number="TZ002",
                airline_id=airline.id,
                origin_id=origin.id,
                destination_id=dest.id,
                departure_time=LATE_DEPARTURE,
                arrival_time=LATE_ARRIVAL,
                duration_minutes=135,
                total_seats=100,
                available_seats=100,
                base_price=Decimal("99.00"),
                created_at=STAMP,
            )
            db.add_all([early, late])
            db.flush()
            booking = Booking(
                reference="QAH-0000TZ01",
                flight_id=early.id,
                passenger_name="Zone Tester",
                passenger_email="passenger@qahub.io",
                seats=1,
                total_amount=Decimal("99.00"),
                owner_user_id=PASSENGER_ID,
                created_at=STAMP,
            )
            db.add(booking)
            db.add(QualityGateRunModel(run_id="TZ-RUN-1", policy_name="PRODUCTION_STRICT", created_at=STAMP))
            db.add(
                EcomOrderModel(
                    order_id="TZ-ORD-1",
                    customer_id="CUST-TZ",
                    customer_email="passenger@qahub.io",
                    items=[],
                    subtotal=Decimal("10.00"),
                    total_amount=Decimal("10.00"),
                    shipping_address={"line1": "1 Zone St"},
                    payment_transaction_id="PAY-TZ-1",
                    owner_user_id=PASSENGER_ID,
                    created_at=STAMP,
                )
            )
            for account_id in ("TZ-ACC-1", "TZ-ACC-2"):
                db.add(
                    FinTechAccountModel(
                        account_id=account_id,
                        iban=f"DE00{account_id}",
                        bic_swift="TESTDEFF",
                        account_holder="Zone Tester",
                        email="passenger@qahub.io",
                        owner_user_id=PASSENGER_ID,
                        balance=Decimal("100.00"),
                        created_at=STAMP,
                    )
                )
            db.flush()
            db.add(
                FinTechTransactionModel(
                    transaction_id="TZ-TXN-1",
                    source_account_id="TZ-ACC-1",
                    destination_account_id="TZ-ACC-2",
                    amount=Decimal("5.00"),
                    created_at=STAMP,
                )
            )
            db.add(
                TelecomSubscriberModel(
                    subscriber_id="SUB-TZ-1",
                    msisdn=MSISDN,
                    iccid="8901000000000000001",
                    imsi="310150000000001",
                    plan_id="PLAN-UNKNOWN",
                    owner_user_id=PASSENGER_ID,
                    created_at=STAMP,
                )
            )
            db.flush()
            db.add(
                TelecomCDRModel(
                    cdr_id="CDR-TZ-1", msisdn=MSISDN, destination="+15550000000", call_type="VOICE", created_at=STAMP
                )
            )
            db.add(
                RequirementTraceModel(
                    requirement_id="REQ-TZ-1",
                    requirement="Timestamps keep their text",
                    created_at=STAMP,
                    updated_at=RESOLVED,
                )
            )
            db.add(
                ProductionIncidentModel(
                    incident_id="INC-TZ-1",
                    severity="LOW",
                    summary="Resolved incident",
                    status="RESOLVED",
                    created_at=STAMP,
                    resolved_at=RESOLVED,
                )
            )
            db.commit()
            return {"booking": booking.id}

    @contextmanager
    def serving(scratch):
        """Route the app's get_db to the scratch database for the duration."""

        def _get_db():
            db = scratch["factory"]()
            try:
                yield db
            finally:
                db.close()

        previous = app.dependency_overrides.get(get_db)
        app.dependency_overrides[get_db] = _get_db
        # The line's in-memory copy would answer instead of the row: read the row.
        telecom_router._SUBSCRIBER_STORE.pop(MSISDN, None)
        try:
            yield
        finally:
            if previous is None:
                app.dependency_overrides.pop(get_db, None)
            else:
                app.dependency_overrides[get_db] = previous

    @pytest.fixture(params=SCHEMAS)
    def schema(request, scratch):
        with scratch["engine"].begin() as conn:
            convert_columns(conn, request.param)
        with serving(scratch):
            yield request.param

    PASSENGER = "passenger@qahub.io"
    QA = "qa@qahub.io"

    def _reads(booking_id: int) -> list[tuple[str, str, str | None]]:
        """(name, path, caller) of every read that returns a stored timestamp."""
        return [
            ("quality gate runs", "/quality-gate/runs?policy=PRODUCTION_STRICT", QA),
            ("quality gate run", "/quality-gate/runs/TZ-RUN-1", QA),
            ("ecommerce orders", "/ecommerce/orders", PASSENGER),
            ("ecommerce order", "/ecommerce/orders/TZ-ORD-1", PASSENGER),
            ("fintech transactions", "/fintech/transactions/TZ-ACC-1", PASSENGER),
            ("telecom subscriber", f"/telecom/subscribers/{MSISDN}", PASSENGER),
            ("telecom cdrs", f"/telecom/subscribers/{MSISDN}/cdrs", PASSENGER),
            ("requirement trace", "/qa/requirements/REQ-TZ-1", QA),
            ("incidents", "/qa/production/incidents?status=RESOLVED", QA),
            ("incident", "/qa/production/incidents/INC-TZ-1", QA),
            ("flight search", "/search/flights?origin=TZA&destination=TZB&travel_date=2030-06-15", None),
            ("flight search alias", "/flights/search?origin=TZA&destination=TZB&travel_date=2030-06-15", None),
            ("flights", "/flights", None),
            ("booking (contract-violation defect body)", f"/bookings/{booking_id}", PASSENGER),
        ]

    def _get(client, path: str, caller: str | None):
        headers = auth_headers(caller) if caller else {}
        if path.startswith("/bookings/"):
            headers["X-Simulate-Defect"] = "SCHEMA_CONTRACT_VIOLATION"
        response = client.get(path, headers=headers)
        assert response.status_code == 200, (path, response.status_code, response.text)
        return response

    def test_driver_returns_naive_or_aware_values_per_schema(scratch, schema):
        with scratch["factory"]() as db:
            value = db.execute(text("SELECT created_at FROM quality_gate_runs WHERE run_id = 'TZ-RUN-1'")).scalar_one()
            assert db.execute(text("SHOW TimeZone")).scalar_one() == "UTC"
        assert (value.tzinfo is not None) == (schema == "timestamptz")
        assert to_aware(value) == to_aware(STAMP)
        with scratch["engine"].connect() as conn:
            types = dict(
                conn.execute(
                    text(
                        "SELECT table_name || '.' || column_name, data_type FROM information_schema.columns "
                        "WHERE table_schema = 'public' AND data_type LIKE 'timestamp%'"
                    )
                ).all()
            )
        expected = "timestamp with time zone" if schema == "timestamptz" else "timestamp without time zone"
        assert {types[f"{t}.{c}"] for t, c in NAIVE_TIMESTAMP_COLUMNS} == {expected}

    def test_stored_timestamps_keep_todays_api_text(client, scratch, schema):
        reads = {name: _get(client, path, caller).json() for name, path, caller in _reads(scratch["ids"]["booking"])}

        [run] = reads["quality gate runs"]
        assert run["evaluated_at"] == STAMP_TEXT
        assert reads["quality gate run"]["evaluated_at"] == STAMP_TEXT
        [order] = [o for o in reads["ecommerce orders"] if o["order_id"] == "TZ-ORD-1"]
        assert order["created_at"] == STAMP_TEXT
        assert reads["ecommerce order"]["created_at"] == STAMP_TEXT
        [txn] = reads["fintech transactions"]
        assert txn["created_at"] == STAMP_TEXT
        assert reads["telecom subscriber"]["created_at"] == STAMP_TEXT
        [cdr] = reads["telecom cdrs"]
        assert cdr["created_at"] == STAMP_TEXT
        assert reads["requirement trace"]["created_at"] == STAMP_TEXT
        assert reads["requirement trace"]["updated_at"] == RESOLVED_TEXT
        [incident] = [i for i in reads["incidents"]["incidents"] if i["incident_id"] == "INC-TZ-1"]
        assert (incident["created_at"], incident["resolved_at"]) == (STAMP_TEXT, RESOLVED_TEXT)
        assert (reads["incident"]["created_at"], reads["incident"]["resolved_at"]) == (STAMP_TEXT, RESOLVED_TEXT)
        for name in ("flight search", "flight search alias"):
            assert [(f["flight_number"], f["departure_time"], f["arrival_time"]) for f in reads[name]] == [
                ("TZ001", "2030-06-15T00:30:00", "2030-06-15T02:30:00"),
                ("TZ002", "2030-06-15T23:45:00", "2030-06-16T02:00:00.250000"),
            ]
        for flight in reads["flights"]:
            assert NAIVE_TEXT.match(flight["departure_time"]) and NAIVE_TEXT.match(flight["arrival_time"]), flight
        assert reads["booking (contract-violation defect body)"]["created_at"] == STAMP_TEXT

    def test_day_search_uses_the_utc_date_on_both_schemas(client, scratch, schema):
        def numbers(day: date) -> list[str]:
            path = f"/search/flights?origin=TZA&destination=TZB&travel_date={day.isoformat()}"
            return [f["flight_number"] for f in _get(client, path, None).json()]

        assert numbers(date(2030, 6, 14)) == []
        assert numbers(date(2030, 6, 15)) == ["TZ001", "TZ002"]
        assert numbers(date(2030, 6, 16)) == []

    def test_flight_seed_rerun_inserts_nothing_on_both_schemas(scratch, schema):
        """seed_flights skips the rows that exist: aware departures still match its naive keys."""
        from app.db.seed_flights import seed_flights

        def flight_count() -> int:
            with scratch["factory"]() as db:
                return db.execute(text("SELECT count(*) FROM flights")).scalar_one()

        before = flight_count()
        assert before > 0
        seed_flights(session_factory=scratch["factory"], today=date(2026, 12, 16))
        assert flight_count() == before

    def test_app_writes_store_the_current_utc_instant(client, scratch, schema):
        """Defaults and assigned "now" values land as UTC although the server's zone is +05:30."""
        incident_id = f"INC-TZ-{schema}-{uuid.uuid4().hex[:6]}"
        before = utc_now()
        with scratch["factory"]() as db:
            db.add(ProductionIncidentModel(incident_id=incident_id, severity="LOW", summary="Open incident"))
            db.commit()
        response = client.post(
            f"/qa/production/incidents/{incident_id}/resolve",
            json={"corrective_action": "Pinned the session time zone"},
            headers=auth_headers(QA),
        )
        after = utc_now()
        assert response.status_code == 200, response.text
        resolved_text = response.json()["resolved_at"]
        assert NAIVE_TEXT.match(resolved_text), resolved_text

        with scratch["factory"]() as db:
            created, resolved = db.execute(
                text("SELECT created_at, resolved_at FROM production_incidents WHERE incident_id = :i"),
                {"i": incident_id},
            ).one()
        slack = timedelta(seconds=1)
        assert before - slack <= to_aware(created) <= after + slack
        assert to_aware(resolved) == to_aware(datetime.fromisoformat(resolved_text))
        # Read back through the API: the same text the resolve call answered.
        detail = _get(client, f"/qa/production/incidents/{incident_id}", QA).json()
        assert detail["resolved_at"] == resolved_text
        assert NAIVE_TEXT.match(detail["created_at"])

    def test_responses_are_byte_identical_across_the_two_schemas(client, scratch):
        reads = _reads(scratch["ids"]["booking"])
        bodies = {}
        try:
            for target in SCHEMAS:
                with scratch["engine"].begin() as conn:
                    convert_columns(conn, target)
                with serving(scratch):
                    bodies[target] = [(name, _get(client, path, caller).content) for name, path, caller in reads]
        finally:
            with scratch["engine"].begin() as conn:
                convert_columns(conn, "timestamp")
        for (name, naive_body), (_, aware_body) in zip(bodies["timestamp"], bodies["timestamptz"]):
            assert naive_body == aware_body, name
        assert b"+00:00" not in b"".join(body for _, body in bodies["timestamptz"])
