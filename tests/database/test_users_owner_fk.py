"""owner_user_id is a foreign key to users.id on all five owner tables (gap-review S2).

On the app database (migrated PostgreSQL in CI; a create_all SQLite database
with foreign keys switched on otherwise):

* a row whose owner_user_id names no user is rejected with IntegrityError;
* a demo user's id, and NULL, are accepted;
* a user who still owns rows cannot be deleted (ON DELETE RESTRICT).
"""

from __future__ import annotations

import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import create_engine, event, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.db.database import Base, engine as app_engine
from app.db.seed import AIRLINES
from app.db.seed_airports import AIRPORTS
from app.db.seed_users import ensure_demo_users
from app.models.airline import Airline
from app.models.airport import Airport
from app.models.booking import Booking
from app.models.ecommerce import EcomOrderModel
from app.models.fintech import FinTechAccountModel
from app.models.flight import Flight
from app.models.healthcare import HealthcarePatientModel
from app.models.telecom import TelecomSubscriberModel
from app.models.user import UserModel
from tests.conftest import rollback_session

DEMO_PASSENGER_ID = 101
NO_SUCH_USER_ID = 987_654_321


def _sqlite_engine_with_foreign_keys():
    eng = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)

    @event.listens_for(eng, "connect")
    def _fk_on(dbapi_conn, _record):
        dbapi_conn.execute("PRAGMA foreign_keys=ON")

    Base.metadata.create_all(eng)
    return eng


@pytest.fixture()
def fk_session():
    """A rolled-back session on a database that enforces the owner foreign keys."""
    if app_engine.dialect.name == "postgresql":
        with rollback_session(app_engine) as session:
            ensure_demo_users(session)  # already there after the migration; a no-op
            yield session
        return
    eng = _sqlite_engine_with_foreign_keys()
    try:
        with Session(eng) as session:
            ensure_demo_users(session)
            yield session
            session.rollback()
    finally:
        eng.dispose()


def _flight_id(session) -> int:
    flight_id = session.execute(select(Flight.id).order_by(Flight.id).limit(1)).scalar()
    if flight_id is not None:
        return flight_id
    airline = Airline(**AIRLINES[0])
    origin, destination = Airport(**AIRPORTS[0]), Airport(**AIRPORTS[1])
    session.add_all([airline, origin, destination])
    session.flush()
    departure = datetime(2030, 1, 1, 8, 0)
    flight = Flight(
        flight_number="QA900",
        airline_id=airline.id,
        origin_id=origin.id,
        destination_id=destination.id,
        departure_time=departure,
        arrival_time=departure + timedelta(minutes=60),
        duration_minutes=60,
        total_seats=10,
        available_seats=10,
        base_price=100,
        active=True,
    )
    session.add(flight)
    session.flush()
    return flight.id


def _key() -> str:
    return uuid.uuid4().hex[:8].upper()


def _booking(session, owner):
    key = _key()
    return Booking(
        reference=f"FK{key}",
        flight_id=_flight_id(session),
        passenger_name="Synthetic Passenger",
        passenger_email=f"fk-{key.lower()}@example.test",
        owner_user_id=owner,
        total_amount=100,
    )


def _patient(_session, owner):
    return HealthcarePatientModel(
        id=f"MRN-FK-{_key()}",
        owner_user_id=owner,
        family_name="Synthetic",
        given_names=["Pat"],
        gender="unknown",
        birth_date="1990-01-01",
    )


def _account(_session, owner):
    key = _key()
    return FinTechAccountModel(
        account_id=f"ACC-FK-{key}",
        owner_user_id=owner,
        iban=f"US00QAFK{key}0000",
        bic_swift="QAHBUS00XXX",
        account_holder="Synthetic Holder",
        email=f"fk-{key.lower()}@example.test",
        balance=Decimal("0.00"),
    )


def _subscriber(_session, owner):
    digits = str(uuid.uuid4().int)[:10]
    return TelecomSubscriberModel(
        subscriber_id=f"SUB-FK-{_key()}",
        owner_user_id=owner,
        msisdn=f"+1{digits}",
        iccid=f"8901{digits}00",
        imsi=f"31026{digits}",
        plan_id="PLAN-BASIC",
    )


def _order(_session, owner):
    key = _key()
    return EcomOrderModel(
        order_id=f"ORD-FK-{key}",
        owner_user_id=owner,
        customer_id=f"CUST-{key}",
        customer_email=f"fk-{key.lower()}@example.test",
        items=[],
        subtotal=Decimal("0.00"),
        total_amount=Decimal("0.00"),
        shipping_address={"country": "US"},
        payment_transaction_id=f"TXN-FK-{key}",
    )


ROW_FACTORIES = {
    "bookings": _booking,
    "healthcare_patients": _patient,
    "fintech_accounts": _account,
    "telecom_subscribers": _subscriber,
    "ecommerce_orders": _order,
}


@contextmanager
def _savepoint(session):
    nested = session.begin_nested()
    try:
        yield
    finally:
        if nested.is_active:
            nested.rollback()


def test_every_owner_table_is_covered():
    owner_tables = {t.name for t in Base.metadata.sorted_tables if "owner_user_id" in t.c}
    assert owner_tables == set(ROW_FACTORIES)


@pytest.mark.parametrize("table", sorted(ROW_FACTORIES))
def test_orphan_owner_is_rejected(fk_session, table):
    row = ROW_FACTORIES[table](fk_session, NO_SUCH_USER_ID)
    with _savepoint(fk_session):
        fk_session.add(row)
        with pytest.raises(IntegrityError):
            fk_session.flush()


@pytest.mark.parametrize("table", sorted(ROW_FACTORIES))
@pytest.mark.parametrize("owner", [DEMO_PASSENGER_ID, None])
def test_demo_user_and_null_owner_are_accepted(fk_session, table, owner):
    with _savepoint(fk_session):
        fk_session.add(ROW_FACTORIES[table](fk_session, owner))
        fk_session.flush()


def test_user_who_owns_rows_cannot_be_deleted(fk_session):
    user = UserModel(id=NO_SUCH_USER_ID, email="fk-owner@example.test", name="Synthetic Owner", source="legacy")
    with _savepoint(fk_session):
        fk_session.add(user)
        fk_session.flush()
        fk_session.add(_account(fk_session, NO_SUCH_USER_ID))
        fk_session.flush()
        fk_session.delete(user)
        with pytest.raises(IntegrityError):
            fk_session.flush()


def test_user_source_is_demo_or_legacy(fk_session):
    with _savepoint(fk_session):
        fk_session.add(UserModel(id=NO_SUCH_USER_ID, email="fk-source@example.test", name="Synthetic", source="other"))
        with pytest.raises(IntegrityError):
            fk_session.flush()


def test_user_email_is_unique(fk_session):
    with _savepoint(fk_session):
        fk_session.add(UserModel(id=NO_SUCH_USER_ID, email="passenger@qahub.io", name="Copy", source="legacy"))
        with pytest.raises(IntegrityError):
            fk_session.flush()
