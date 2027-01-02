"""CHECK constraints and unique flight instances from migration c8d9e0f1a2b3 (roadmap P2-7),
and the flight seat range CHECK from migration a9b0c1d2e3f4.

The rows go through ``db_rollback_session``: on PostgreSQL (CI) that is the
Alembic-migrated test database, so these tests prove the migration's NOT VALID
constraints still refuse every new bad row; offline it is the SQLite fixture
built from the models' ``__table_args__``. Every write is rolled back.

The last tests keep the three copies of each rule in step: the model, the
migration's frozen condition and the enums the code writes from.
"""

import importlib.util
import re
import uuid
from datetime import datetime
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import CheckConstraint, select, text
from sqlalchemy.exc import IntegrityError

from app.db.database import Base
from app.models import (
    Airline,
    Airport,
    Booking,
    EcomOrderModel,
    EcomProductModel,
    EcomReturnModel,
    FinTechAccountModel,
    FinTechTransactionModel,
    Flight,
    Payment,
    ProductionIncidentModel,
    QualityGateRunModel,
    RequirementTraceModel,
    TelecomCDRModel,
    TelecomSubscriberModel,
)
from app.models.booking import BookingStatus
from app.models.ecommerce import ORDER_STATUSES, RETURN_STATUSES
from app.models.payment import PaymentMethod, PaymentStatus, ThreeDSStatus
from app.models.telecom import SUBSCRIBER_STATUSES
from tests.database.pg_scalar_evidence import record_row_count, record_sqlstate, record_unvalidated_or_missing
from tests.database.seat_boundary_evidence import record_seat_boundary

MIGRATION = (
    Path(__file__).resolve().parents[2]
    / "backend"
    / "migrations"
    / "versions"
    / "c8d9e0f1a2b3_check_constraints_and_list_indexes.py"
)


def _load_migration():
    spec = importlib.util.spec_from_file_location(f"_mig_{uuid.uuid4().hex}", MIGRATION)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _tag() -> str:
    return uuid.uuid4().hex[:8].upper()


def _digits(count: int) -> str:
    return f"{uuid.uuid4().int % 10**count:0{count}d}"


@pytest.fixture
def graph(db_rollback_session):
    """One valid row per constrained table, plus the parents they need."""
    db = db_rollback_session
    tag = _tag()
    airline = db.execute(select(Airline)).scalars().first()
    airports = db.execute(select(Airport).limit(2)).scalars().all()
    assert airline is not None and len(airports) == 2, "the test database must be seeded"
    flight = Flight(
        flight_number=f"CK{tag[:6]}",
        airline_id=airline.id,
        origin_id=airports[0].id,
        destination_id=airports[1].id,
        departure_time=datetime(2031, 1, 2, 3, 4),
        arrival_time=datetime(2031, 1, 2, 5, 4),
        duration_minutes=120,
        total_seats=10,
        available_seats=10,
        base_price=100,
    )
    db.add(flight)
    db.flush()
    booking = Booking(
        reference=f"CK{tag}",
        flight_id=flight.id,
        passenger_name="Check Constraint",
        passenger_email="ck@example.com",
        seats=1,
        base_fare=100,
        ancillary_amount=0,
        total_amount=100,
        status="CONFIRMED",
    )
    db.add(booking)
    order = EcomOrderModel(
        order_id=f"ORD-CK-{tag}",
        customer_id="CUST-CK",
        customer_email="ck@example.com",
        items=[],
        status="PAYMENT_AUTHORIZED",
        subtotal=10,
        total_amount=10,
        shipping_address={},
        payment_transaction_id=f"TXN-CK-{tag}",
    )
    db.add(order)
    # Returns reference a catalog product (migration e5f6a7b8c9d0).
    product = EcomProductModel(
        sku=f"SKU-CK-{tag}", name="Check", category="test", price=Decimal("5.00"), stock_quantity=1
    )
    db.add(product)
    subscriber = TelecomSubscriberModel(
        subscriber_id=f"SUB-CK-{tag}",
        msisdn=f"+4915{_digits(9)}",
        iccid=f"8949{_digits(15)}",
        imsi=f"26201{_digits(10)}",
        plan_id="PLAN-CK",
        status="active",
    )
    db.add(subscriber)
    accounts = [
        FinTechAccountModel(
            account_id=f"ACC-CK-{tag}-{n}",
            iban=f"DE00CK{tag}{n}",
            bic_swift="CKDEDEFF",
            account_holder="Check",
            email="ck@example.com",
            balance=Decimal("100.00"),
        )
        for n in (1, 2)
    ]
    db.add_all(accounts)
    db.flush()
    return {
        "db": db,
        "tag": tag,
        "flight": flight,
        "booking": booking,
        "order": order,
        "product": product,
        "subscriber": subscriber,
        "accounts": accounts,
    }


def _row(graph, kind: str, **overrides):
    """A valid, not yet added row of ``kind``; overrides make it invalid."""
    tag = _tag()
    rows = {
        "flight": lambda: Flight(
            flight_number=f"CF{tag[:6]}",
            airline_id=graph["flight"].airline_id,
            origin_id=graph["flight"].origin_id,
            destination_id=graph["flight"].destination_id,
            departure_time=datetime(2031, 2, 3, 4, 5),
            arrival_time=datetime(2031, 2, 3, 6, 5),
            duration_minutes=120,
            total_seats=10,
            available_seats=10,
            base_price=100,
        ),
        "booking": lambda: Booking(
            reference=f"CB{tag}",
            flight_id=graph["flight"].id,
            passenger_name="Check",
            passenger_email="ck@example.com",
            seats=1,
            base_fare=100,
            ancillary_amount=0,
            total_amount=100,
            status="CONFIRMED",
        ),
        "payment": lambda: Payment(
            booking_id=graph["booking"].id,
            amount=Decimal("100.00"),
            method="UPI",
            status="PAID",
            three_ds_status="NOT_REQUIRED",
            authorization_status="AUTHORIZED",
            retry_count=0,
        ),
        "product": lambda: EcomProductModel(
            sku=f"SKU-CK-{tag}", name="Check", category="test", price=Decimal("5.00"), stock_quantity=1
        ),
        "order": lambda: EcomOrderModel(
            order_id=f"ORD-CK-{tag}",
            customer_id="CUST-CK",
            customer_email="ck@example.com",
            items=[],
            status="PAYMENT_AUTHORIZED",
            subtotal=10,
            discount_amount=0,
            shipping_cost=0,
            tax_amount=0,
            total_amount=10,
            shipping_address={},
            payment_transaction_id=f"TXN-CK-{tag}",
        ),
        "return": lambda: EcomReturnModel(
            return_id=f"RET-CK-{tag}",
            order_id=graph["order"].order_id,
            sku=graph["product"].sku,
            quantity=1,
            reason="check",
            refund_amount=Decimal("5.00"),
            status="DISBURSED",
        ),
        "transaction": lambda: FinTechTransactionModel(
            transaction_id=f"TXN-CK-{tag}",
            source_account_id=graph["accounts"][0].account_id,
            destination_account_id=graph["accounts"][1].account_id,
            amount=Decimal("1.00"),
            status="SETTLED",
        ),
        "subscriber": lambda: TelecomSubscriberModel(
            subscriber_id=f"SUB-CK-{tag}",
            msisdn=f"+4916{_digits(9)}",
            iccid=f"8949{_digits(15)}",
            imsi=f"26202{_digits(10)}",
            plan_id="PLAN-CK",
            status="active",
            minutes_used=0,
            sms_used=0,
            data_used_mb=0,
        ),
        "cdr": lambda: TelecomCDRModel(
            cdr_id=f"CDR-CK-{tag}",
            msisdn=graph["subscriber"].msisdn,
            destination="+49301234567",
            call_type="voice",
            duration_seconds=60,
            bytes_transferred=0,
            rated_amount=Decimal("0.10"),
        ),
        "gate_run": lambda: QualityGateRunModel(
            run_id=f"QG-CK-{tag}", policy_name="ck", passed=True, status="PASSED", total_tests=1, passed_tests=1
        ),
        "trace": lambda: RequirementTraceModel(
            requirement_id=f"REQ-CK-{tag}", requirement="check", status="READY_FOR_IMPLEMENTATION"
        ),
        "incident": lambda: ProductionIncidentModel(
            incident_id=f"INC-CK-{tag}", severity="HIGH", status="OPEN", summary="check"
        ),
    }
    row = rows[kind]()
    for key, value in overrides.items():
        setattr(row, key, value)
    return row


VIOLATIONS = [
    # A negative capacity also breaks the seat range CHECK (a9b0c1d2e3f4), which
    # PostgreSQL may report first: either name proves the row is refused.
    ("flight", {"total_seats": -1}, "ck_flights_total_seats_non_negative|ck_flights_available_seats_within_capacity"),
    ("flight", {"base_price": -1}, "ck_flights_base_price_non_negative"),
    ("flight", {"available_seats": -1}, "ck_flights_available_seats_within_capacity"),
    ("flight", {"available_seats": 11}, "ck_flights_available_seats_within_capacity"),  # total_seats=10
    ("booking", {"seats": 0}, "ck_bookings_seats_positive"),
    ("booking", {"base_fare": -1}, "ck_bookings_base_fare_non_negative"),
    ("booking", {"ancillary_amount": -1}, "ck_bookings_ancillary_amount_non_negative"),
    ("booking", {"total_amount": -1}, "ck_bookings_total_amount_non_negative"),
    ("booking", {"status": "PENDING"}, "ck_bookings_status"),
    ("payment", {"amount": Decimal("0.00")}, "ck_payments_amount_positive"),
    ("payment", {"retry_count": -1}, "ck_payments_retry_count_non_negative"),
    ("payment", {"method": "CARD"}, "ck_payments_method"),
    ("payment", {"status": "SETTLED"}, "ck_payments_status"),
    ("payment", {"three_ds_status": "MAYBE"}, "ck_payments_three_ds_status"),
    ("payment", {"authorization_status": "APPROVED"}, "ck_payments_authorization_status"),
    ("product", {"price": Decimal("-0.01")}, "ck_ecommerce_products_price_non_negative"),
    ("product", {"weight_kg": Decimal("-1")}, "ck_ecommerce_products_weight_non_negative"),
    ("product", {"stock_quantity": -1}, "ck_ecommerce_products_stock_non_negative"),
    ("order", {"subtotal": -1}, "ck_ecommerce_orders_subtotal_non_negative"),
    ("order", {"discount_amount": -1}, "ck_ecommerce_orders_discount_non_negative"),
    ("order", {"shipping_cost": -1}, "ck_ecommerce_orders_shipping_non_negative"),
    ("order", {"tax_amount": -1}, "ck_ecommerce_orders_tax_non_negative"),
    ("order", {"total_amount": -1}, "ck_ecommerce_orders_total_non_negative"),
    ("order", {"status": "LOST"}, "ck_ecommerce_orders_status"),
    ("return", {"quantity": 0}, "ck_ecommerce_returns_quantity_positive"),
    ("return", {"refund_amount": Decimal("0")}, "ck_ecommerce_returns_refund_amount_positive"),
    ("return", {"status": "PAID_OUT"}, "ck_ecommerce_returns_status"),
    ("transaction", {"amount": Decimal("0")}, "ck_fintech_transactions_amount_positive"),
    ("transaction", {"status": "PENDING"}, "ck_fintech_transactions_status"),
    ("subscriber", {"status": "ACTIVE"}, "ck_telecom_subscribers_status"),
    ("subscriber", {"minutes_used": -1}, "ck_telecom_subscribers_minutes_used_non_negative"),
    ("subscriber", {"sms_used": -1}, "ck_telecom_subscribers_sms_used_non_negative"),
    ("subscriber", {"data_used_mb": Decimal("-1")}, "ck_telecom_subscribers_data_used_non_negative"),
    ("cdr", {"duration_seconds": -1}, "ck_telecom_cdrs_duration_non_negative"),
    ("cdr", {"bytes_transferred": -1}, "ck_telecom_cdrs_bytes_non_negative"),
    ("cdr", {"rated_amount": Decimal("-0.01")}, "ck_telecom_cdrs_rated_amount_non_negative"),
    ("gate_run", {"status": "WARN"}, "ck_quality_gate_runs_status"),
    ("gate_run", {"failed_tests": -1}, "ck_quality_gate_runs_failed_tests_non_negative"),
    ("trace", {"status": "DONE"}, "ck_requirement_traces_status"),
    ("incident", {"status": "CLOSED"}, "ck_production_incidents_status"),
]


@pytest.mark.parametrize("kind, overrides, constraint", VIOLATIONS, ids=[case[2] for case in VIOLATIONS])
def test_bad_row_is_refused(graph, kind, overrides, constraint, request):
    db = graph["db"]
    with pytest.raises(IntegrityError) as refused:
        with db.begin_nested():
            db.add(_row(graph, kind, **overrides))
            db.flush()
    assert any(name in str(refused.value.orig) for name in constraint.split("|"))
    record_sqlstate(request, db, refused.value)


@pytest.mark.parametrize(
    "kind, overrides",
    [("booking", {"status": status.value}) for status in BookingStatus]
    + [("payment", {"status": "REFUNDED"}), ("payment", {"amount": Decimal("0.01")})]
    + [("return", {"status": "DISBURSED"}), ("order", {"total_amount": 0})]
    + [("gate_run", {"status": "FAILED"}), ("incident", {"status": "RESOLVED"})]
    + [("trace", {"status": "PLAN_READY_FOR_CONTROLLED_IMPLEMENTATION"})]
    + [("flight", {"available_seats": 0}), ("flight", {"available_seats": 10})],  # sold out / empty
)
def test_values_the_code_writes_are_accepted(graph, kind, overrides, request):
    db = graph["db"]
    with db.begin_nested():
        row = _row(graph, kind, **overrides)
        db.add(row)
        db.flush()
        if kind == "flight":
            record_seat_boundary(request, db, operation="insert", seats=row.available_seats, capacity=row.total_seats)
    record_row_count(request, db, row)


def test_sold_out_stock_is_accepted(graph, request):
    """Gap closed (S4): stock may reach 0; below 0 is refused (see the refusal cases above)."""
    db = graph["db"]
    with db.begin_nested():
        db.add(row := _row(graph, "product", stock_quantity=0))
        db.flush()
    record_row_count(request, db, row)


@pytest.mark.parametrize("seats", [-2, 11])
def test_updating_a_flight_out_of_its_seat_range_is_refused(graph, seats, request):
    """migration a9b0c1d2e3f4: also an UPDATE of an existing row is checked (NOT VALID only skips old rows)."""
    db = graph["db"]
    capacity = graph["flight"].total_seats
    with pytest.raises(IntegrityError) as refused:
        with db.begin_nested():
            graph["flight"].available_seats = seats
            db.flush()
    record_seat_boundary(request, db, operation="update", seats=seats, capacity=capacity, error=refused.value)
    assert "ck_flights_available_seats_within_capacity" in str(refused.value.orig)
    record_sqlstate(request, db, refused.value)


def test_flight_instance_key_is_unique(graph, request):
    db = graph["db"]
    existing = graph["flight"]
    with pytest.raises(IntegrityError) as refused:
        with db.begin_nested():
            db.add(_row(graph, "flight", flight_number=existing.flight_number, departure_time=existing.departure_time))
            db.flush()
    message = str(refused.value.orig)
    record_sqlstate(request, db, refused.value)
    # PostgreSQL names the constraint; SQLite names the columns.
    assert "uq_flights_flight_number_departure_time" in message or "flights.flight_number" in message
    # Same flight number on another departure is a different instance.
    with db.begin_nested():
        db.add(_row(graph, "flight", flight_number=existing.flight_number))
        db.flush()


def test_checks_are_installed_and_validated_at_head_on_postgres(db_rollback_session, request):
    """PostgreSQL: every new CHECK exists. The migration adds them NOT VALID (old rows
    are not scanned, see test_migration_constraint_safety.py); migration a2b3c4d5e6f7
    then validates them, and the test database has no old bad rows, so all are valid.

    SQLite has no NOT VALID; there the CHECKs are part of each table's DDL.
    """
    db = db_rollback_session
    names = {name for checks in _load_migration().CHECKS.values() for name, _ in checks}
    if db.bind.dialect.name == "postgresql":
        rows = db.execute(
            text("SELECT conname, convalidated FROM pg_constraint WHERE contype = 'c' AND conname = ANY(:names)"),
            {"names": sorted(names)},
        ).all()
        assert {name for name, _ in rows} == names
        unvalidated = sorted(name for name, valid in rows if not valid)
        record_unvalidated_or_missing(request, db, len(unvalidated) + len(names - {name for name, _ in rows}))
        assert unvalidated == [], f"expected validated at head, found NOT VALID: {unvalidated}"
    else:
        ddl = " ".join(row[0] or "" for row in db.execute(text("SELECT sql FROM sqlite_master")).all())
        assert sorted(name for name in names if name not in ddl) == []


def _model_checks() -> dict[str, dict[str, str]]:
    found: dict[str, dict[str, str]] = {}
    for table in Base.metadata.sorted_tables:
        for constraint in table.constraints:
            if isinstance(constraint, CheckConstraint) and constraint.name:
                found.setdefault(table.name, {})[constraint.name] = str(constraint.sqltext)
    return found


def test_migration_conditions_match_the_models():
    """alembic check ignores CHECKs, so compare the migration's frozen copy with the models."""
    model = _model_checks()
    migration = _load_migration().CHECKS
    for table, checks in migration.items():
        assert dict(checks) == {
            name: condition for name, condition in model.get(table, {}).items() if name in dict(checks)
        }, table
    migration_names = {name for checks in migration.values() for name, _ in checks}
    older = {"ck_fintech_accounts_balance_non_negative"}  # migration a7c8d9e0f1b2
    newer = {
        "ck_flights_available_seats_within_capacity",  # migration a9b0c1d2e3f4
        "ck_ecommerce_products_stock_non_negative",  # migration e5f6a7b8c9d0
        # migration f6a7b8c9d0e1 (new table, checked by test_order_lines_migration_backfill.py)
        "ck_ecommerce_order_lines_line_no_positive",
        "ck_ecommerce_order_lines_unit_price_non_negative",
        "ck_ecommerce_order_lines_quantity_positive",
        # migration e6f7a8b9c0d1 (new users table, checked by test_users_owner_fk.py)
        "ck_users_source",
    }
    model_names = {name for checks in model.values() for name in checks}
    # healthcare_* models are not covered by this migration.
    assert model_names - migration_names - older - newer == set()


def _values(condition: str) -> list[str]:
    return re.findall(r"'([^']*)'", condition)


def test_status_checks_cover_the_enums_the_code_writes():
    from domains.ecommerce.models import OrderStatus, ReturnStatus
    from domains.telecom.models import SubscriptionStatus

    checks = {name: condition for c in _load_migration().CHECKS.values() for name, condition in c}
    assert _values(checks["ck_bookings_status"]) == [s.value for s in BookingStatus]
    assert _values(checks["ck_payments_status"]) == [s.value for s in PaymentStatus]
    assert "REFUNDED" in _values(checks["ck_payments_status"])  # routers/bookings.py cancel refund
    assert _values(checks["ck_payments_method"]) == [m.value for m in PaymentMethod]
    assert _values(checks["ck_payments_three_ds_status"]) == [s.value for s in ThreeDSStatus]
    assert list(ORDER_STATUSES) == [s.value for s in OrderStatus]
    assert _values(checks["ck_ecommerce_orders_status"]) == list(ORDER_STATUSES)
    # DISBURSED is written by POST /ecommerce/refunds but is not a ReturnStatus member.
    assert list(RETURN_STATUSES) == [s.value for s in ReturnStatus] + ["DISBURSED"]
    assert _values(checks["ck_ecommerce_returns_status"]) == list(RETURN_STATUSES)
    assert list(SUBSCRIBER_STATUSES) == [s.value for s in SubscriptionStatus]
    assert _values(checks["ck_telecom_subscribers_status"]) == list(SUBSCRIBER_STATUSES)


def test_one_of_builds_an_in_list_and_rejects_quotes():
    from app.models._constraints import one_of

    assert one_of("status", ["A", "B"]) == "status IN ('A', 'B')"
    with pytest.raises(ValueError):
        one_of("status", ["it's"])
    with pytest.raises(ValueError):
        one_of("status", [])
