"""Typed response contract for the FinTech and Telecom routers (roadmap P2-11).

Every route of both routers declares a Pydantic ``response_model``, so the
OpenAPI breaking-change gate (qa-engine/openapi_diff.py) can see its shape.
Typing must not change what clients receive: each test captures the raw value
the handler returned and requires the HTTP response bytes to equal what FastAPI
sent for that value while the route had no response_model (``jsonable_encoder``
+ ``JSONResponse``): no key dropped, renamed, reordered or added, and keys that
only one branch sends stay absent (not null) in the other.
"""

import secrets
from datetime import datetime, timezone

import fastapi.routing
import pytest
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse

from app.core.auth import User
from app.main import app
from app.routers import telecom
from domains.fintech.factories import AccountFactory
from domains.telecom.factories import SubscriberFactory
from domains.telecom.models import SubscriptionStatus
from tests.conftest import auth_headers, auth_headers_for_user

# (method, path, success status, component the success response references, is a list)
TYPED_ROUTES = [
    ("post", "/fintech/accounts", "201", "BankAccount", False),
    ("get", "/fintech/accounts", "200", "BankAccount", True),
    ("get", "/fintech/accounts/{account_id}", "200", "BankAccount", False),
    ("get", "/fintech/transactions/{account_id}", "200", "FinTechTransaction", True),
    ("post", "/fintech/transfers", "201", "FinTechTransferReceipt", False),
    ("post", "/fintech/transfers/swift", "201", "FinTechSwiftReceipt", False),
    ("post", "/fintech/kyc/verify", "200", "KYCVerificationResponse", False),
    ("post", "/fintech/fraud/evaluate", "200", "FraudEvaluationResponse", False),
    ("post", "/fintech/exchange/calculate", "200", "FXExchangeResponse", False),
    ("get", "/fintech/defects", "200", "FinTechDefectSummary", True),
    ("post", "/telecom/reset", "200", "TelecomResetResult", False),
    ("get", "/telecom/plans", "200", "DataPlan", True),
    ("post", "/telecom/subscribers", "201", "Subscriber", False),
    ("get", "/telecom/subscribers/{msisdn}", "200", "TelecomSubscriberProfile", False),
    ("get", "/telecom/subscribers/{msisdn}/cdrs", "200", "CDRHistoryItem", True),
    ("post", "/telecom/subscribers/{msisdn}/status", "200", "Subscriber", False),
    ("post", "/telecom/subscribers/{msisdn}/sim-swap", "200", "TelecomSimSwapResult", False),
    ("post", "/telecom/cdr/rate", "200", "RateCDRResponse", False),
]

QA_STAFF = auth_headers("qa@qahub.io")


def _legacy_body(raw) -> bytes:
    """The bytes FastAPI sent for ``raw`` while the route had no response_model."""
    return JSONResponse(jsonable_encoder(raw)).body


@pytest.fixture
def raw_returns(monkeypatch):
    """Records the value each handler returned, before FastAPI serialised it."""
    captured = []
    real = fastapi.routing.serialize_response

    async def spy(**kwargs):
        captured.append(kwargs["response_content"])
        return await real(**kwargs)

    monkeypatch.setattr(fastapi.routing, "serialize_response", spy)
    return captured


def _assert_unchanged(response, raw_returns, status_code=200):
    assert response.status_code == status_code, response.text
    assert raw_returns, "the handler's return value was not captured"
    assert response.content == _legacy_body(raw_returns[-1])
    raw_returns.clear()


def _user(role="passenger"):
    n = 97000 + secrets.randbelow(2000)
    return User(id=n, email=f"typed-domain-{n}@example.test", name="Typed Domain", role=role)


@pytest.mark.parametrize("method,path,status,component,is_list", TYPED_ROUTES)
def test_route_success_response_references_its_model(method, path, status, component, is_list):
    schema = app.openapi()["paths"][path][method]["responses"][status]["content"]["application/json"]["schema"]
    if is_list:
        assert schema["type"] == "array", schema
    holder = schema["items"] if is_list else schema
    assert holder.get("$ref") == f"#/components/schemas/{component}", schema


def test_every_fintech_and_telecom_route_is_typed():
    typed = {(m, p) for m, p, *_ in TYPED_ROUTES}
    seen = {
        (method, path)
        for path, item in app.openapi()["paths"].items()
        if path.startswith(("/fintech/", "/telecom/"))
        for method in item
    }
    assert seen == typed, sorted(seen ^ typed)


def test_branch_only_keys_are_optional_in_the_schema():
    schemas = app.openapi()["components"]["schemas"]
    assert set(schemas["FinTechTransferReceipt"]["required"]).isdisjoint({"simulated_defect", "persisted"})
    assert "_diagnostic_trace" in schemas["TelecomSubscriberProfile"]["properties"]
    assert "_diagnostic_trace" not in schemas["TelecomSubscriberProfile"]["required"]
    assert set(schemas["TelecomSimSwapResult"]["required"]) == {"status", "twin_sim_active"}


# ---------------------------------------------------------------------------
# FinTech
# ---------------------------------------------------------------------------


def test_fintech_transfer_history_swift_and_defects_bytes_unchanged(client, raw_returns):
    headers = auth_headers_for_user(_user())
    ids = []
    for _ in range(2):
        account = AccountFactory.build(balance=900.0)
        created = client.post("/fintech/accounts", json=account.model_dump(), headers=headers)
        assert created.status_code == 201, created.text
        ids.append(account.account_id)
    raw_returns.clear()
    source, destination = ids

    body = {"source_account_id": source, "destination_account_id": destination, "amount": "12.50"}
    real = client.post("/fintech/transfers", json=body, headers=headers)
    _assert_unchanged(real, raw_returns, 201)
    assert list(real.json()) == [
        "transaction_id",
        "timestamp",
        "source_account_id",
        "destination_account_id",
        "amount",
        "currency",
        "source_new_balance",
        "dest_new_balance",
        "status",
    ]

    simulated = client.post("/fintech/transfers", json=body, headers={**headers, "X-Simulate-Defect": "DEF-FT-001"})
    _assert_unchanged(simulated, raw_returns, 201)
    assert simulated.json()["simulated_defect"] == "DEF-FT-001" and simulated.json()["persisted"] is False

    history = client.get(f"/fintech/transactions/{source}", headers=headers)
    _assert_unchanged(history, raw_returns)
    assert [row["transaction_id"] for row in history.json()] == [real.json()["transaction_id"]]

    swift = {
        "message_id": "MSG-TYPED-001",
        "instruction_id": "INSTR-TYPED-001",
        "debtor_name": "Typed Debtor",
        "debtor_iban": "GB29NWBK60161331926819",
        "debtor_agent_bic": "NWBKGB2L",
        "creditor_name": "Typed Creditor",
        "creditor_iban": "DE89370400440532013000",
        "creditor_agent_bic": "COBADEFFXXX",
        "instructed_amount": 1250.75,
        "instructed_currency": "EUR",
    }
    _assert_unchanged(client.post("/fintech/transfers/swift", json=swift, headers=QA_STAFF), raw_returns, 201)

    defects = client.get("/fintech/defects")
    _assert_unchanged(defects, raw_returns)
    assert all("code" in row for row in defects.json())


# ---------------------------------------------------------------------------
# Telecom
# ---------------------------------------------------------------------------


@pytest.fixture
def telecom_line(client):
    telecom.reset_telecom_store()
    headers = auth_headers_for_user(_user())
    sub = SubscriberFactory.build(500000 + secrets.randbelow(400000), status=SubscriptionStatus.ACTIVE)
    payload = sub.model_dump(mode="json")
    # A client-sent aware timestamp: the old route echoed it as isoformat() ("+00:00", not "Z").
    payload["created_at"] = datetime(2026, 1, 2, 3, 4, 5, 678000, tzinfo=timezone.utc).isoformat()
    created = client.post("/telecom/subscribers", json=payload, headers=headers)
    assert created.status_code == 201, created.text
    yield sub.msisdn, headers
    telecom.reset_telecom_store()


def test_telecom_subscriber_profile_bytes_unchanged(client, raw_returns, telecom_line):
    msisdn, headers = telecom_line
    raw_returns.clear()

    masked = client.get(f"/telecom/subscribers/{msisdn}", headers=headers)
    _assert_unchanged(masked, raw_returns)
    body = masked.json()
    assert "_diagnostic_trace" not in body
    assert body["sim"]["puk_code"] == "********" and body["sim"]["imsi"].endswith("*********")
    assert body["created_at"] == "2026-01-02T03:04:05.678000+00:00"

    leaked = client.get(f"/telecom/subscribers/{msisdn}", headers={**headers, "X-Simulate-Defect": "DEF-TC-006"})
    _assert_unchanged(leaked, raw_returns)
    assert list(leaked.json())[-1] == "_diagnostic_trace"
    assert leaked.json()["_diagnostic_trace"]["cpni_violation_flag"] is True


def _new_sim():
    """A valid SIM no other line holds (ICCID and IMSI are unique in the database)."""
    n = secrets.randbelow(10**9)
    return {"new_iccid": f"89399{n:014d}", "new_imsi": f"310299{n:09d}"}


def test_telecom_sim_swap_and_reset_bytes_unchanged(client, raw_returns, telecom_line):
    msisdn, headers = telecom_line
    raw_returns.clear()

    race = client.post(
        f"/telecom/subscribers/{msisdn}/sim-swap",
        json=_new_sim(),
        headers={**headers, "X-Simulate-Defect": "DEF-TC-001"},
    )
    _assert_unchanged(race, raw_returns)
    assert list(race.json()) == ["status", "active_iccids", "active_imsis", "twin_sim_active"]

    swap = client.post(
        f"/telecom/subscribers/{msisdn}/sim-swap",
        json=_new_sim(),
        headers=headers,
    )
    _assert_unchanged(swap, raw_returns)
    assert list(swap.json()) == ["status", "new_iccid", "old_iccid_deactivated", "twin_sim_active"]

    reset = client.post("/telecom/reset", headers=QA_STAFF)
    _assert_unchanged(reset, raw_returns)
    assert reset.json() == {"status": "RESET", "message": "Telecom in-memory stores cleared"}
