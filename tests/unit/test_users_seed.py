"""Seeding users (gap-review S2): demo users first, insert-only, idempotent.

Runs on a throwaway SQLite database with foreign keys switched on, so a seed
that wrote an owned row before its user would fail here.
"""

from __future__ import annotations

import pytest
from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.auth import DEMO_USERS
from app.db import seed_fintech_e2e, seed_users
from app.db.database import Base
from app.models.fintech import FinTechAccountModel
from app.models.user import UserModel


@pytest.fixture()
def session_factory():
    eng = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)

    @event.listens_for(eng, "connect")
    def _fk_on(dbapi_conn, _record):
        dbapi_conn.execute("PRAGMA foreign_keys=ON")

    Base.metadata.create_all(eng)
    try:
        yield sessionmaker(bind=eng, autoflush=False, autocommit=False)
    finally:
        eng.dispose()


def _users(factory) -> list[tuple]:
    with factory() as db:
        return [
            tuple(row)
            for row in db.execute(
                select(UserModel.id, UserModel.email, UserModel.name, UserModel.role, UserModel.source).order_by(
                    UserModel.id
                )
            )
        ]


def test_demo_user_rows_never_carry_a_password():
    rows = seed_users.demo_user_rows()
    assert sorted(r["id"] for r in rows) == sorted(u["id"] for u in DEMO_USERS.values())
    assert all(set(r) == {"id", "email", "name", "role", "source"} and r["source"] == "demo" for r in rows)


def test_seed_users_is_idempotent_and_insert_only(session_factory):
    assert seed_users.seed_users(session_factory) == len(DEMO_USERS)
    first = _users(session_factory)
    assert [u[0] for u in first] == sorted(u["id"] for u in DEMO_USERS.values())

    # A legacy row and an edited demo row stay exactly as they are.
    with session_factory() as db:
        db.add(UserModel(id=9001, email="legacy-user-9001@users.invalid", name="Legacy owner 9001", source="legacy"))
        db.get(UserModel, 101).name = "Renamed By Owner"
        db.commit()
    before = _users(session_factory)

    assert seed_users.seed_users(session_factory) == 0
    assert seed_users.seed_users(session_factory) == 0
    assert _users(session_factory) == before
    assert len(before) == len(DEMO_USERS) + 1


def test_seed_users_adds_only_missing_demo_users(session_factory):
    with session_factory() as db:
        db.add(UserModel(id=101, email="passenger@qahub.io", name="Alice Passenger", role="passenger", source="demo"))
        db.commit()
    assert seed_users.seed_users(session_factory) == len(DEMO_USERS) - 1
    assert len(_users(session_factory)) == len(DEMO_USERS)


def test_fintech_e2e_seed_creates_the_owner_first(session_factory, monkeypatch):
    """On a database without users the E2E seed adds the demo users before the accounts (FK on)."""
    monkeypatch.setattr(seed_fintech_e2e, "SessionLocal", session_factory)
    assert seed_fintech_e2e.seed_fintech_e2e_accounts() == seed_fintech_e2e.E2E_ACCOUNT_COUNT
    assert seed_fintech_e2e.seed_fintech_e2e_accounts() == seed_fintech_e2e.E2E_ACCOUNT_COUNT  # rerun: no change
    assert len(_users(session_factory)) == len(DEMO_USERS)
    with session_factory() as db:
        owners = set(db.execute(select(FinTechAccountModel.owner_user_id)).scalars())
    assert owners == {DEMO_USERS[seed_fintech_e2e.E2E_PASSENGER_EMAIL]["id"]}
