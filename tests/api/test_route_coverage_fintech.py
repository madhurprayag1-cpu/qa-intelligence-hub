"""HTTP tests for FinTech transfer error paths (gap review S7: domain 404s).

Business rules pinned here:
- a transfer naming an unknown source or destination account answers 404 and
  moves no money;
- missing parameters or a non-positive amount answer 422;
- a malformed amount should answer 422 but currently answers 500 (known gap,
  pinned by test_known_gap_transfer_with_malformed_amount_answers_500).
"""
import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.routers.fintech import reset_fintech_store
from domains.fintech.factories import AccountFactory

MISSING_ACCOUNT = "ACC-DOES-NOT-EXIST"


@pytest.fixture(autouse=True)
def clean_fintech_store():
    reset_fintech_store()
    yield
    reset_fintech_store()


def _open_account(client, index: int, balance: float = 500.0) -> str:
    account = AccountFactory.build(balance=balance, index=index)
    created = client.post("/fintech/accounts", json=account.model_dump())
    assert created.status_code == 201
    return account.account_id


def _balance(client, account_id: str) -> float:
    response = client.get(f"/fintech/accounts/{account_id}")
    assert response.status_code == 200
    return response.json()["balance"]


def test_transfer_from_unknown_source_is_404(client):
    destination = _open_account(client, 9101)

    response = client.post(
        "/fintech/transfers",
        json={"source_account_id": MISSING_ACCOUNT, "destination_account_id": destination, "amount": 10},
    )

    assert response.status_code == 404
    assert response.json()["detail"] == f"Source account '{MISSING_ACCOUNT}' not found."
    assert _balance(client, destination) == 500.0


def test_transfer_to_unknown_destination_is_404_and_debits_nothing(client):
    source = _open_account(client, 9102)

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


@pytest.mark.parametrize("amount", ["abc", None])
def test_known_gap_transfer_with_malformed_amount_answers_500(amount):
    """KNOWN GAP: POST /fintech/transfers calls float(payload['amount']) on an
    untyped dict, so a non-numeric or null amount raises ValueError/TypeError
    and the API answers 500 instead of a 422 validation error
    (fintech.py execute_transfer). The correct behaviour is 422."""
    client = TestClient(app, raise_server_exceptions=False)

    response = client.post(
        "/fintech/transfers",
        json={"source_account_id": "ACC-A", "destination_account_id": "ACC-B", "amount": amount},
    )

    assert response.status_code == 500, (
        f"Known gap changed: malformed amount {amount!r} now answers "
        f"{response.status_code}, not 500. When this fails the bug is fixed: flip this "
        "test to assert the correct behaviour (422 validation error) and drop 'known_gap' "
        "from its name."
    )
