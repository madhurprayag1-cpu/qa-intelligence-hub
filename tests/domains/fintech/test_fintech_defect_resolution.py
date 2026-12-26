"""FinTech X-Simulate-Defect values map to exactly one registry defect (roadmap P2-1).

``resolve_defect()`` accepts a FINTECH_DEFECT_REGISTRY key (the defect type,
e.g. ``KYC_TIER_LIMIT_BYPASS``) or that entry's code (``DEF-FT-003``). Every
other value, such as the old ``IDOR_STATEMENT_LEAK`` alias or another domain's
code, turns on no defect. Each code fires the defect the registry and
GET /fintech/defects document for it, and no other.
"""

import re
import secrets

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.routers import fintech as fintech_router
from domains.fintech.defects import FINTECH_DEFECT_REGISTRY, FinTechDefectType
from domains.fintech.factories import AccountFactory, FraudAnomalyFactory, TransferFactory
from domains.fintech.models import KYCTier
from tests.conftest import auth_headers


@pytest.fixture
def client():
    return TestClient(app, headers=auth_headers())


def _index() -> int:
    return 400_000 + secrets.randbelow(500_000)


@pytest.mark.parametrize("key", sorted(FINTECH_DEFECT_REGISTRY))
def test_resolve_defect_accepts_registry_keys_and_their_codes(key):
    expected = FinTechDefectType(key)
    assert fintech_router.resolve_defect(key) is expected
    assert fintech_router.resolve_defect(FINTECH_DEFECT_REGISTRY[key].code) is expected


@pytest.mark.parametrize(
    "value",
    [
        None,
        "",
        "IDOR_STATEMENT_LEAK",
        "FRAUD_VELOCITY_RULE_EVASION",
        "DEF-FT-007",
        "def-ft-001",
        "DEF-HC-001",
        "DEF-EC-001",
        "STALE_INVENTORY",
    ],
)
def test_resolve_defect_rejects_values_outside_the_registry(value):
    assert fintech_router.resolve_defect(value) is None


def test_every_registry_code_is_unique():
    codes = [definition.code for definition in FINTECH_DEFECT_REGISTRY.values()]
    assert len(codes) == len(set(codes))


def _kyc_transfer(client):
    src = AccountFactory.build(balance=20000.0, kyc_tier=KYCTier.TIER_1_BASIC, index=_index())
    dst = AccountFactory.build(balance=100.0, index=_index())
    assert client.post("/fintech/accounts", json=src.model_dump()).status_code == 201
    assert client.post("/fintech/accounts", json=dst.model_dump()).status_code == 201
    return TransferFactory.build_transfer_payload(
        source_account_id=src.account_id, destination_account_id=dst.account_id, amount=5000.0
    )


def test_precision_drift_code_does_not_bypass_the_kyc_limit(client):
    # DEF-FT-002 is PRECISION_ROUNDING_DRIFT; it used to switch off the KYC check too.
    payload = _kyc_transfer(client)
    resp = client.post("/fintech/transfers", json=payload, headers={"X-Simulate-Defect": "DEF-FT-002"})
    assert resp.status_code == 422


def test_kyc_bypass_code_bypasses_the_kyc_limit(client):
    payload = _kyc_transfer(client)
    resp = client.post("/fintech/transfers", json=payload, headers={"X-Simulate-Defect": "DEF-FT-003"})
    assert resp.status_code == 201
    assert resp.json()["amount"] == 5000.0


def test_precision_drift_code_fires_the_rounding_drift(client):
    payload = {"from_currency": "USD", "to_currency": "EUR", "amount": 1000.0}
    resp = client.post("/fintech/exchange/calculate", json=payload, headers={"X-Simulate-Defect": "DEF-FT-002"})
    assert resp.status_code == 200
    assert resp.json()["drift_detected"] is True


def test_unregistered_velocity_alias_does_not_bypass_fraud_rules(client):
    spike = FraudAnomalyFactory.build_velocity_spike_request().model_dump()
    normal = client.post("/fintech/fraud/evaluate", json=spike).json()["action"]
    assert normal != "ALLOW"
    resp = client.post(
        "/fintech/fraud/evaluate", json=spike, headers={"X-Simulate-Defect": "FRAUD_VELOCITY_RULE_EVASION"}
    )
    assert resp.status_code == 200
    assert resp.json()["action"] == normal
    bypass = client.post("/fintech/fraud/evaluate", json=spike, headers={"X-Simulate-Defect": "DEF-FT-004"})
    assert bypass.json()["action"] == "ALLOW"


def test_velocity_switch_describes_the_limit_that_the_rule_uses(client):
    definition = FINTECH_DEFECT_REGISTRY[FinTechDefectType.FRAUD_VELOCITY_BYPASS]
    limit = int(re.search(r"(?:more than|>) (\d+) transactions", definition.description).group(1))

    def action(count: int, **headers) -> str:
        body = {"account_id": "ACC-LIMIT-01", "amount": 100.0, "transactions_in_last_minute": count}
        return client.post("/fintech/fraud/evaluate", json=body, headers=headers).json()["action"]

    assert action(limit) == "ALLOW"
    assert action(limit + 1) == "CHALLENGE_2FA"
    assert action(limit + 1, **definition.headers) == "ALLOW"


def test_unregistered_idor_alias_does_not_open_the_account(client):
    account = AccountFactory.build(index=_index())
    assert client.post("/fintech/accounts", json=account.model_dump()).status_code == 201
    path = f"/fintech/accounts/{account.account_id}"
    leak = client.get(path, headers={"X-User-Role": "unauthorized", "X-Simulate-Defect": "IDOR_STATEMENT_LEAK"})
    assert leak.status_code == 403
    idor = client.get(path, headers={"X-User-Role": "unauthorized", "X-Simulate-Defect": "DEF-FT-006"})
    assert idor.status_code == 200
