"""FinTech transfer rules: daily KYC limit, currency, inactive accounts, list offset.

Business rules pinned here:
- the KYC limit is a daily one: it counts what the source account has already
  sent since 00:00 UTC plus the new transfer (incoming money and yesterday's
  transfers do not count), in units of the account's own currency;
- both accounts of a transfer hold the same currency: there is no conversion;
- an inactive account neither sends nor receives;
- a refused transfer answers 422, changes no balance and stores nothing;
- two transfers racing on one account cannot both use the same allowance
  (PostgreSQL row lock);
- an offset the database cannot hold answers 422, and the published parameter
  does not change.
"""

from __future__ import annotations

import os
import threading
import time
import uuid
from datetime import timedelta, timezone
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text

from app.core.timeutil import utc_now
from app.db.database import SessionLocal, engine
from app.models.fintech import FinTechAccountModel, FinTechTransactionModel
from app.routers import fintech as fintech_router
from domains.fintech.models import BankAccount, Currency, KYCTier
from tests.conftest import auth_headers

OWNER = auth_headers("passenger@qahub.io")
MAX_DATABASE_OFFSET = 2**63 - 1
MIDNIGHT = utc_now().astimezone(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
NOON = MIDNIGHT + timedelta(hours=12)


@pytest.fixture(autouse=True)
def noon(monkeypatch):
    """The router's clock stands at noon UTC, so no test can run across midnight."""
    monkeypatch.setattr(fintech_router, "utc_now", lambda: NOON)


def _open(
    client: TestClient,
    balance: float = 100_000.0,
    tier: KYCTier = KYCTier.TIER_1_BASIC,
    currency: Currency = Currency.USD,
    is_active: bool = True,
) -> str:
    """Unique account ID and IBAN on every call, so reruns on a kept database never collide."""
    tag = uuid.uuid4().hex[:12].upper()
    account = BankAccount(
        account_id=f"ACC-FTL-{tag[:8]}",
        iban=f"GB00QAFL{tag}",
        bic_swift="QAHBGB2LXXX",
        account_holder="Limit Tester",
        email="limits@example.test",
        balance=balance,
        kyc_tier=tier,
        currency=currency,
        is_active=is_active,
    )
    created = client.post("/fintech/accounts", json=account.model_dump(mode="json"), headers=OWNER)
    assert created.status_code == 201, created.text
    return account.account_id


def _transfer(client: TestClient, src: str, dst: str, amount: str, defect: str | None = None, **body):
    headers = {**OWNER, "X-Simulate-Defect": defect} if defect else OWNER
    return client.post(
        "/fintech/transfers",
        json={"source_account_id": src, "destination_account_id": dst, "amount": amount, **body},
        headers=headers,
    )


def _ledger(*account_ids: str) -> tuple[list[Decimal], int]:
    """The stored balances (in the given order) and how many transfers left these accounts."""
    with SessionLocal() as db:
        balances = [Decimal(db.get(FinTechAccountModel, account_id).balance) for account_id in account_ids]
        sent = db.execute(
            select(FinTechTransactionModel).where(FinTechTransactionModel.source_account_id.in_(account_ids))
        ).scalars()
        return balances, len(sent.all())


def _store_transfer(db, src: str, dst: str, amount: str, created_at) -> None:
    db.add(
        FinTechTransactionModel(
            transaction_id=f"TXN-{uuid.uuid4().hex[:16].upper()}",
            source_account_id=src,
            destination_account_id=dst,
            amount=Decimal(amount),
            currency="USD",
            description="Stored by a test",
            status="SETTLED",
            created_at=created_at,
        )
    )


def _message(response) -> str:
    return response.json()["detail"][0]["msg"]


# --- the daily limit ------------------------------------------------------------


@pytest.mark.requirement("REQ-FT-TRANSFER-001")
@pytest.mark.parametrize(
    "tier, at_limit, over_limit",
    [
        (KYCTier.TIER_1_BASIC, "1000.00", "1000.01"),
        (KYCTier.TIER_2_VERIFIED, "25000.00", "25000.01"),
    ],
)
def test_one_transfer_may_use_the_whole_limit_and_not_a_cent_more(client, tier, at_limit, over_limit):
    dst = _open(client, balance=0.0)

    over_src = _open(client, tier=tier)
    over = _transfer(client, over_src, dst, over_limit)
    assert over.status_code == 422, over.text
    assert over.json()["detail"][0]["loc"] == ["body", "amount"]
    assert _ledger(over_src, dst) == ([Decimal("100000"), Decimal("0")], 0)

    exact = _transfer(client, _open(client, tier=tier), dst, at_limit)
    assert exact.status_code == 201, exact.text


@pytest.mark.requirement("REQ-FT-TRANSFER-001")
def test_the_second_transfer_of_the_day_counts_the_first(client):
    src, dst = _open(client), _open(client, balance=0.0)
    assert _transfer(client, src, dst, "600").status_code == 201

    second = _transfer(client, src, dst, "600")

    assert second.status_code == 422, second.text
    assert "600.00 USD already sent today" in _message(second)
    assert _ledger(src, dst) == ([Decimal("99400"), Decimal("600")], 1)
    # What is left of the allowance is still usable, to the cent.
    assert _transfer(client, src, dst, "400.01").status_code == 422
    assert _transfer(client, src, dst, "400.00").status_code == 201
    assert _transfer(client, src, dst, "0.01").status_code == 422


@pytest.mark.requirement("REQ-FT-TRANSFER-001")
def test_only_money_sent_since_midnight_utc_counts(client):
    src, dst = _open(client), _open(client, balance=5000.0)
    with SessionLocal() as db:
        _store_transfer(db, src, dst, "1000.00", MIDNIGHT - timedelta(microseconds=1))  # yesterday
        _store_transfer(db, dst, src, "1000.00", MIDNIGHT)  # received, not sent
        _store_transfer(db, src, dst, "300.00", MIDNIGHT)  # the first moment of today
        db.commit()

    assert _transfer(client, src, dst, "700.01").status_code == 422
    assert _transfer(client, src, dst, "700.00").status_code == 201


@pytest.mark.requirement("REQ-FT-TRANSFER-001")
def test_enhanced_tier_has_no_daily_limit(client):
    src, dst = _open(client, tier=KYCTier.TIER_3_ENHANCED), _open(client, balance=0.0)

    assert _transfer(client, src, dst, "30000").status_code == 201
    assert _transfer(client, src, dst, "30000").status_code == 201


@pytest.mark.requirement("REQ-FT-TRANSFER-001", "REQ-FT-DEFECT-001")
def test_limit_bypass_simulation_also_skips_the_daily_sum(client):
    src, dst = _open(client), _open(client, balance=0.0)
    assert _transfer(client, src, dst, "1000").status_code == 201
    assert _transfer(client, src, dst, "1").status_code == 422

    bypassed = _transfer(client, src, dst, "600", defect="DEF-FT-003")

    assert bypassed.status_code == 201, bypassed.text
    assert _ledger(src, dst) == ([Decimal("98400"), Decimal("1600")], 2)


@pytest.mark.requirement("REQ-FT-TRANSFER-001")
def test_the_limit_counts_units_of_the_accounts_own_currency(client):
    src, dst = _open(client, currency=Currency.JPY), _open(client, currency=Currency.JPY)

    over = _transfer(client, src, dst, "1000.01")

    assert over.status_code == 422
    assert "limit of 1000.00 JPY" in _message(over)
    assert _transfer(client, src, dst, "1000.00").status_code == 201


# --- currency and account state ---------------------------------------------------


@pytest.mark.requirement("REQ-FT-TRANSFER-001")
def test_transfer_between_two_currencies_is_refused(client):
    usd, jpy = _open(client), _open(client, currency=Currency.JPY)

    refused = _transfer(client, usd, jpy, "10")

    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"][0]["loc"] == ["body", "destination_account_id"]
    assert "USD" in _message(refused) and "JPY" in _message(refused)
    assert _ledger(usd, jpy) == ([Decimal("100000"), Decimal("100000")], 0)


@pytest.mark.requirement("REQ-FT-TRANSFER-001")
def test_a_stated_currency_must_be_the_source_accounts(client):
    src, dst = _open(client), _open(client)

    refused = _transfer(client, src, dst, "10", currency="EUR")

    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"][0]["loc"] == ["body", "currency"]
    assert _ledger(src, dst)[1] == 0
    assert _transfer(client, src, dst, "10", currency="USD").status_code == 201


@pytest.mark.requirement("REQ-FT-TRANSFER-001")
@pytest.mark.parametrize(
    "inactive, field", [("source", "source_account_id"), ("destination", "destination_account_id")]
)
def test_an_inactive_account_neither_sends_nor_receives(client, inactive, field):
    src = _open(client, is_active=inactive != "source")
    dst = _open(client, is_active=inactive != "destination")

    refused = _transfer(client, src, dst, "10")

    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"][0]["loc"] == ["body", field]
    assert "inactive" in _message(refused)
    assert _ledger(src, dst) == ([Decimal("100000"), Decimal("100000")], 0)


# --- list offset ------------------------------------------------------------------


@pytest.mark.parametrize("path", ["/fintech/accounts", "/fintech/transactions/{account_id}"])
def test_offset_the_database_cannot_hold_is_422(client, path):
    url = path.format(account_id=_open(client))

    largest = client.get(url, headers=OWNER, params={"offset": MAX_DATABASE_OFFSET})
    assert (largest.status_code, largest.json()) == (200, [])

    for offset in (MAX_DATABASE_OFFSET + 1, 10**40):
        refused = client.get(url, headers=OWNER, params={"offset": offset})
        assert refused.status_code == 422, refused.text
        assert refused.json()["detail"][0]["loc"] == ["query", "offset"]


@pytest.mark.parametrize("path", ["/fintech/accounts", "/fintech/transactions/{account_id}"])
def test_published_offset_parameter_is_unchanged(client, path):
    parameters = client.get("/openapi.json").json()["paths"][path]["get"]["parameters"]

    offset = next(p for p in parameters if p["name"] == "offset")
    assert offset == {
        "name": "offset",
        "in": "query",
        "required": False,
        "schema": {"type": "integer", "minimum": 0, "default": 0, "title": "Offset"},
    }


# --- two sessions on PostgreSQL ---------------------------------------------------


def test_two_session_limit_test_is_defined_on_ci_postgres():
    """The race test needs row locks: it is defined on PostgreSQL only, never skipped."""
    on_postgres = engine.dialect.name == "postgresql"
    defined = "test_daily_total_is_read_after_the_account_lock" in globals()
    assert defined == on_postgres
    if os.environ.get("CI") == "true" and os.environ.get("DATABASE_URL", "").startswith("postgresql"):
        assert defined, "CI runs on PostgreSQL but the two-session limit test is not defined"


if engine.dialect.name == "postgresql":

    def _wait_until_blocked_by(holder_pid: int, thread: threading.Thread) -> bool:
        """True once a session waits for a lock of ``holder_pid``; False if the thread ended first."""
        deadline = time.monotonic() + 30
        with SessionLocal() as db:
            while time.monotonic() < deadline:
                waiting = db.execute(
                    text("SELECT count(*) FROM pg_stat_activity WHERE :pid = ANY(pg_blocking_pids(pid))"),
                    {"pid": holder_pid},
                ).scalar_one()
                db.rollback()
                if waiting:
                    return True
                thread.join(timeout=0.01)
                if not thread.is_alive():
                    return False
        raise AssertionError("the request neither finished nor waited for the lock in 30 seconds")

    @pytest.mark.requirement("REQ-FT-TRANSFER-001")
    def test_daily_total_is_read_after_the_account_lock(client):
        """Another instance is storing a transfer of 600 when a second one arrives.

        The second must wait for the account and then count the first.
        """
        src, dst = _open(client), _open(client, balance=0.0)
        results: list = []

        with SessionLocal() as other:
            holder_pid = other.execute(text("SELECT pg_backend_pid()")).scalar_one()
            # Both rows in account-id order, as a real transfer does, so the two sessions cannot deadlock.
            for account_id in sorted([src, dst]):
                other.get(FinTechAccountModel, account_id, with_for_update=True)
            thread = threading.Thread(target=lambda: results.append(_transfer(client, src, dst, "600")))
            thread.start()
            try:
                waited = _wait_until_blocked_by(holder_pid, thread)
                _store_transfer(other, src, dst, "600.00", NOON)
                other.commit()
            finally:
                other.rollback()
                thread.join(timeout=30)

        assert waited, "the transfer did not wait for the account lock"
        assert results[0].status_code == 422, results[0].text
        assert "600.00 USD already sent today" in _message(results[0])
        assert _ledger(src, dst)[1] == 1

    @pytest.mark.requirement("REQ-FT-TRANSFER-001")
    def test_parallel_transfers_share_one_daily_allowance(client):
        """Eight transfers of 300 at once on a 1,000 limit: exactly three fit."""
        src, dst = _open(client), _open(client, balance=0.0)
        workers = 8
        start = threading.Barrier(workers)
        codes: list[int] = []

        def send() -> None:
            start.wait(timeout=30)
            codes.append(_transfer(client, src, dst, "300").status_code)

        threads = [threading.Thread(target=send) for _ in range(workers)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=60)

        assert sorted(codes) == [201] * 3 + [422] * 5
        assert _ledger(src, dst) == ([Decimal("99100"), Decimal("900")], 3)
