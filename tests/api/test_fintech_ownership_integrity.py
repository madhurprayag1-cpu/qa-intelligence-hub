"""FinTech ownership, fail-closed storage and transfer integrity.

Roadmap P1-1, P1-2, P1-3 (FinTech part) and gap review M3 (FinTech part).

Business rules pinned here:
- a customer sees, lists and moves money only from their own accounts; another
  customer's account answers 404 exactly like a missing one (admin may act on
  any account); paying INTO another customer's account is allowed;
- re-posting an existing account ID answers 409 and never overwrites its balance;
- a customer with no accounts lists [] (never other customers' accounts);
- a database failure answers 503 and nothing is reported as created;
- two transfers racing for the same balance can never both succeed: the second
  waits for the first and is refused (no overdraft, no money created);
- list endpoints are paginated (limit default 50, max 200).

The race tests run on whatever database the suite uses: PostgreSQL in CI
(DATABASE_URL set) and otherwise a temporary SQLite file with real separate
connections (the shared in-memory fixture cannot model two transactions).
"""

from __future__ import annotations

import logging
import os
import threading
import time
import uuid
from decimal import Decimal
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session, sessionmaker

from app.core.auth import User
from app.db.database import Base, SessionLocal, get_db
from app.main import app
from app.models.fintech import FinTechAccountModel, FinTechTransactionModel
from app.routers.fintech import DB_UNAVAILABLE_DETAIL, LIST_MAX_LIMIT
from domains.fintech.models import BankAccount, KYCTier
from tests.conftest import auth_headers, auth_headers_for_user

OWNER = auth_headers("passenger@qahub.io")  # demo passenger, id 101
ADMIN = auth_headers("admin@qahub.io")


def _user(role: str = "passenger") -> User:
    uid = 500_000 + uuid.uuid4().int % 400_000
    return User(id=uid, email=f"ft-{uid}@example.test", name="FinTech Test", role=role)


def _account_payload(balance: float = 1000.0, kyc_tier: KYCTier = KYCTier.TIER_3_ENHANCED) -> dict:
    """Unique account ID and IBAN on every call, so reruns on a kept database never collide."""
    tag = uuid.uuid4().hex[:12].upper()
    return BankAccount(
        account_id=f"ACC-FTI-{tag[:8]}",
        iban=f"GB00QAFT{tag}",
        bic_swift="QAHBGB2LXXX",
        account_holder="Ownership Tester",
        email="owner@example.test",
        balance=balance,
        kyc_tier=kyc_tier,
    ).model_dump(mode="json")


def _open(client: TestClient, headers: dict, balance: float = 1000.0) -> str:
    payload = _account_payload(balance)
    response = client.post("/fintech/accounts", json=payload, headers=headers)
    assert response.status_code == 201, response.text
    return payload["account_id"]


def _balance(client: TestClient, account_id: str) -> float:
    response = client.get(f"/fintech/accounts/{account_id}", headers=ADMIN)
    assert response.status_code == 200, response.text
    return response.json()["balance"]


def _transfer(client: TestClient, headers: dict, src: str, dst: str, amount) -> object:
    return client.post(
        "/fintech/transfers",
        json={"source_account_id": src, "destination_account_id": dst, "amount": amount},
        headers=headers,
    )


@pytest.fixture
def api(client):
    return client


# --------------------------------------------------------------------------
# P1-2: ownership on every read and write
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "intruder",
    [
        auth_headers_for_user(_user()),
        auth_headers("qa@qahub.io"),
        auth_headers("release@qahub.io"),
    ],
    ids=["other_passenger", "qa_engineer", "release_manager"],
)
def test_non_owner_cannot_read_or_move_money_from_an_account(api, intruder):
    victim = _open(api, OWNER, balance=1000.0)
    sink = _open(api, intruder, balance=0.0)

    read = api.get(f"/fintech/accounts/{victim}", headers=intruder)
    assert read.status_code == 404
    assert read.json()["detail"] == f"Bank account '{victim}' not found."

    history = api.get(f"/fintech/transactions/{victim}", headers=intruder)
    assert history.status_code == 404

    listed = api.get("/fintech/accounts", headers=intruder, params={"limit": LIST_MAX_LIMIT})
    assert listed.status_code == 200
    assert victim not in {a["account_id"] for a in listed.json()}

    stolen = _transfer(api, intruder, victim, sink, 400)
    assert stolen.status_code == 404
    assert stolen.json()["detail"] == f"Source account '{victim}' not found."
    assert _balance(api, victim) == 1000.0
    assert _balance(api, sink) == 0.0


def test_owner_and_admin_can_move_money_and_anyone_may_be_paid(api):
    other = auth_headers_for_user(_user())
    mine = _open(api, OWNER, balance=1000.0)
    theirs = _open(api, other, balance=0.0)

    paid = _transfer(api, OWNER, mine, theirs, 100)
    assert paid.status_code == 201, paid.text
    assert paid.json()["source_new_balance"] == 900.0
    assert paid.json()["dest_new_balance"] == 100.0

    by_admin = _transfer(api, ADMIN, mine, theirs, "50.25")
    assert by_admin.status_code == 201, by_admin.text
    assert _balance(api, mine) == 849.75
    assert _balance(api, theirs) == 150.25

    # The payee sees the incoming transfer in their own history.
    history = api.get(f"/fintech/transactions/{theirs}", headers=other)
    assert history.status_code == 200
    assert {t["amount"] for t in history.json()} == {100.0, 50.25}


def test_reposting_an_existing_account_id_is_409_and_keeps_the_balance(api):
    victim_payload = _account_payload(balance=1000.0)
    assert api.post("/fintech/accounts", json=victim_payload, headers=OWNER).status_code == 201

    attacker = auth_headers_for_user(_user())
    overwrite = dict(victim_payload, balance=0.0)
    response = api.post("/fintech/accounts", json=overwrite, headers=attacker)

    assert response.status_code == 409
    assert _balance(api, victim_payload["account_id"]) == 1000.0


def test_duplicate_iban_is_409_not_a_silent_success(api):
    first = _account_payload()
    assert api.post("/fintech/accounts", json=first, headers=OWNER).status_code == 201
    clash = dict(_account_payload(), iban=first["iban"])

    response = api.post("/fintech/accounts", json=clash, headers=OWNER)

    assert response.status_code == 409
    assert api.get(f"/fintech/accounts/{clash['account_id']}", headers=ADMIN).status_code == 404


# --------------------------------------------------------------------------
# P1-1: no fail-open fallbacks
# --------------------------------------------------------------------------


def test_customer_without_accounts_lists_nothing(api):
    _open(api, OWNER)  # someone else's data exists

    response = api.get("/fintech/accounts", headers=auth_headers_for_user(_user()))

    assert response.status_code == 200
    assert response.json() == []


def _broken_session(fail_on: str) -> MagicMock:
    session = MagicMock(spec=Session)
    error = OperationalError("SELECT 1", {}, Exception("connection refused"))
    if fail_on == "read":
        session.get.side_effect = error
        session.execute.side_effect = error
    else:
        session.get.return_value = None
        session.commit.side_effect = error
    return session


@pytest.fixture
def broken_db():
    """Replaces get_db with a session that fails; yields a setter for the failure mode."""
    previous = app.dependency_overrides.get(get_db)
    holder: dict = {}

    def use(fail_on: str) -> MagicMock:
        session = _broken_session(fail_on)
        holder["session"] = session
        app.dependency_overrides[get_db] = lambda: session
        return session

    yield use
    if previous is None:
        app.dependency_overrides.pop(get_db, None)
    else:
        app.dependency_overrides[get_db] = previous


@pytest.mark.parametrize(
    "method, path, body",
    [
        ("GET", "/fintech/accounts", None),
        ("GET", "/fintech/accounts/ACC-FTI-ANY", None),
        ("GET", "/fintech/transactions/ACC-FTI-ANY", None),
        ("POST", "/fintech/accounts", "account"),
        ("POST", "/fintech/transfers", {"source_account_id": "ACC-A", "destination_account_id": "ACC-B", "amount": 5}),
    ],
)
def test_database_read_failure_answers_503(broken_db, caplog, method, path, body):
    session = broken_db("read")
    client = TestClient(app, raise_server_exceptions=False)
    json_body = _account_payload() if body == "account" else body

    with caplog.at_level(logging.ERROR, logger="qahub.fintech"):
        response = client.request(method, path, json=json_body, headers=OWNER)

    assert response.status_code == 503, response.text
    assert response.json()["detail"] == DB_UNAVAILABLE_DETAIL
    assert any("database error" in r.getMessage() for r in caplog.records)
    session.rollback.assert_called()


def test_failed_account_write_is_503_never_201(broken_db):
    session = broken_db("write")
    client = TestClient(app, raise_server_exceptions=False)

    response = client.post("/fintech/accounts", json=_account_payload(), headers=OWNER)

    assert response.status_code == 503
    assert response.json()["detail"] == DB_UNAVAILABLE_DETAIL
    session.rollback.assert_called()


# --------------------------------------------------------------------------
# M3: pagination
# --------------------------------------------------------------------------


def test_account_and_transaction_lists_are_paginated(api):
    user = auth_headers_for_user(_user())
    ids = [_open(api, user, balance=100.0) for _ in range(3)]
    for _ in range(3):
        assert _transfer(api, user, ids[0], ids[1], 1).status_code == 201

    first = api.get("/fintech/accounts", headers=user, params={"limit": 2})
    rest = api.get("/fintech/accounts", headers=user, params={"limit": 2, "offset": 2})
    assert first.status_code == rest.status_code == 200
    assert len(first.json()) == 2 and len(rest.json()) == 1
    assert {a["account_id"] for a in first.json() + rest.json()} == set(ids)

    page = api.get(f"/fintech/transactions/{ids[0]}", headers=user, params={"limit": 2})
    assert page.status_code == 200 and len(page.json()) == 2
    assert len(api.get(f"/fintech/transactions/{ids[0]}", headers=user).json()) == 3


@pytest.mark.parametrize("params", [{"limit": LIST_MAX_LIMIT + 1}, {"limit": 0}, {"offset": -1}])
@pytest.mark.parametrize("path", ["/fintech/accounts", "/fintech/transactions/ACC-FTI-ANY"])
def test_list_limits_are_bounded(api, path, params):
    assert api.get(path, params=params, headers=OWNER).status_code == 422


# --------------------------------------------------------------------------
# P1-3: the database is the ledger; concurrent transfers cannot overdraw
# --------------------------------------------------------------------------


@pytest.fixture
def race_db(tmp_path):
    """A session factory with real, separate connections, wired into the app.

    PostgreSQL when DATABASE_URL is set (CI); otherwise a SQLite file, because
    the shared single-connection in-memory fixture cannot hold two transactions.
    """
    previous = app.dependency_overrides.get(get_db)
    if "DATABASE_URL" in os.environ:
        factory = SessionLocal
        engine = None
    else:
        engine = create_engine(
            f"sqlite:///{tmp_path / 'race.db'}",
            connect_args={"check_same_thread": False, "timeout": 30},
        )
        Base.metadata.create_all(engine)
        factory = sessionmaker(bind=engine, autoflush=False, autocommit=False)

        def _get_race_db():
            db = factory()
            try:
                yield db
            finally:
                db.close()

        app.dependency_overrides[get_db] = _get_race_db
    try:
        yield factory
    finally:
        if engine is not None:
            if previous is None:
                app.dependency_overrides.pop(get_db, None)
            else:
                app.dependency_overrides[get_db] = previous
            engine.dispose()


def _post_in_thread(client: TestClient, results: list, src: str, dst: str, amount, barrier=None):
    def run():
        if barrier is not None:
            barrier.wait()
        results.append(_transfer(client, OWNER, src, dst, amount))

    thread = threading.Thread(target=run)
    thread.start()
    return thread


def _ledger(factory, *account_ids: str):
    with factory() as db:
        balances = {
            row.account_id: Decimal(row.balance)
            for row in db.execute(
                select(FinTechAccountModel).where(FinTechAccountModel.account_id.in_(account_ids))
            ).scalars()
        }
        txns = (
            db.execute(
                select(FinTechTransactionModel).where(FinTechTransactionModel.source_account_id.in_(account_ids))
            )
            .scalars()
            .all()
        )
    return balances, len(txns)


def test_transfer_waits_for_a_concurrent_debit_and_is_refused(race_db):
    """Another instance is mid-transfer on the source row; this transfer must wait
    for it, then see the new balance and refuse (before P1-3 it overwrote it)."""
    client = TestClient(app, raise_server_exceptions=False)
    src = _open(client, OWNER, balance=100.0)
    dst = _open(client, OWNER, balance=0.0)

    other_instance = race_db()
    other_instance.execute(
        text("UPDATE fintech_accounts SET balance = balance - 70 WHERE account_id = :id"), {"id": src}
    )  # uncommitted: holds the row (PostgreSQL) or the write lock (SQLite)
    results: list = []
    thread = _post_in_thread(client, results, src, dst, 70)
    time.sleep(0.5)
    assert thread.is_alive(), f"transfer did not wait for the lock: {results[0].status_code if results else '?'}"
    other_instance.commit()
    other_instance.close()
    thread.join(timeout=30)

    assert not thread.is_alive()
    assert results[0].status_code == 409, results[0].text
    balances, txn_count = _ledger(race_db, src, dst)
    assert balances == {src: Decimal("30"), dst: Decimal("0")}
    assert txn_count == 0


def test_two_concurrent_transfers_cannot_both_spend_the_same_balance(race_db):
    client = TestClient(app, raise_server_exceptions=False)
    src = _open(client, OWNER, balance=100.0)
    dst = _open(client, OWNER, balance=0.0)

    barrier = threading.Barrier(2)
    results: list = []
    threads = [_post_in_thread(client, results, src, dst, 70, barrier) for _ in range(2)]
    for thread in threads:
        thread.join(timeout=30)

    assert sorted(r.status_code for r in results) == [201, 409], [r.text for r in results]
    balances, txn_count = _ledger(race_db, src, dst)
    assert balances == {src: Decimal("30"), dst: Decimal("70")}
    assert txn_count == 1
