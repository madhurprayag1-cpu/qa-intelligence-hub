"""HTTP tests for FinTech transfer error paths (gap review S7: domain 404s).

Business rules pinned here:
- a transfer naming an unknown source or destination account answers 404 and
  moves no money;
- missing parameters or a non-positive amount answer 422;
- a malformed, null, non-finite, over-precise or oversized amount answers 422
  (roadmap P1-3: the body is a typed model and the amount a Decimal).
"""

import pytest
from fastapi.testclient import TestClient

from app.main import app
from domains.fintech.factories import AccountFactory
from tests.conftest import auth_headers, authenticated

MISSING_ACCOUNT = "ACC-DOES-NOT-EXIST"


@pytest.fixture(autouse=True)
def _passenger_session(client):
    """Fintech routes need a bearer token off Vercel (roadmap P1-6); act as the
    passenger demo user, who used to be the anonymous fallback identity."""
    with authenticated(client):
        yield


def _open_account(client, balance: float = 500.0) -> str:
    # Without an index the factory makes a new IBAN in every run.
    account = AccountFactory.build(balance=balance)
    created = client.post("/fintech/accounts", json=account.model_dump())
    assert created.status_code == 201
    return account.account_id


def _balance(client, account_id: str) -> float:
    response = client.get(f"/fintech/accounts/{account_id}")
    assert response.status_code == 200
    return response.json()["balance"]


def test_transfer_from_unknown_source_is_404(client):
    destination = _open_account(client)

    response = client.post(
        "/fintech/transfers",
        json={"source_account_id": MISSING_ACCOUNT, "destination_account_id": destination, "amount": 10},
    )

    assert response.status_code == 404
    assert response.json()["detail"] == f"Source account '{MISSING_ACCOUNT}' not found."
    assert _balance(client, destination) == 500.0


def test_transfer_to_unknown_destination_is_404_and_debits_nothing(client):
    source = _open_account(client)

    response = client.post(
        "/fintech/transfers",
        json={"source_account_id": source, "destination_account_id": MISSING_ACCOUNT, "amount": 10},
    )

    assert response.status_code == 404
    assert response.json()["detail"] == f"Destination account '{MISSING_ACCOUNT}' not found."
    assert _balance(client, source) == 500.0


@pytest.mark.parametrize(
    "payload",
    [
        {"destination_account_id": "ACC-B", "amount": 10},
        {"source_account_id": "ACC-A", "amount": 10},
        {"source_account_id": "ACC-A", "destination_account_id": "ACC-B", "amount": 0},
        {"source_account_id": "ACC-A", "destination_account_id": "ACC-B", "amount": -5},
    ],
)
def test_transfer_with_missing_parameters_or_non_positive_amount_is_422(client, payload):
    response = client.post("/fintech/transfers", json=payload)

    assert response.status_code == 422
    detail = response.json()["detail"]
    assert isinstance(detail, list)
    assert "positive amount required" in detail[0]["msg"]


@pytest.mark.parametrize("amount", ["abc", None, "NaN", "Infinity", "10.005", 1e20, True, [10]])
def test_transfer_with_malformed_amount_is_422(amount):
    """A malformed amount is a validation error (422), never a 500 (was a known gap)."""
    client = TestClient(app, raise_server_exceptions=False, headers=auth_headers())

    response = client.post(
        "/fintech/transfers",
        json={"source_account_id": "ACC-A", "destination_account_id": "ACC-B", "amount": amount},
    )

    assert response.status_code == 422, response.text
    detail = response.json()["detail"]
    assert isinstance(detail, list) and detail
    if amount is not None:
        assert detail[0]["loc"][-1] == "amount"
