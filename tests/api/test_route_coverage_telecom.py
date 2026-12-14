"""HTTP tests for POST /telecom/reset and the telecom 404 paths (gap review S7).

Business rules pinned here:
- reset clears the hermetic subscriber store, so lifecycle calls on a line
  provisioned before the reset answer 404 afterwards;
- reset is idempotent and only accepts POST;
- in production the reset is denied (403) and the store is left untouched;
- status changes and SIM swaps on an unknown MSISDN answer 404, and invalid
  target states answer 422.
"""
import pytest

from app.core.config import settings
from app.core.production_safety import ProductionSafetyMiddleware
from app.routers.telecom import reset_telecom_store
from domains.telecom.factories import SubscriberFactory
from domains.telecom.models import SubscriptionStatus

RESET_BODY = {"status": "RESET", "message": "Telecom in-memory stores cleared"}
PROD_DENIED = "This operation is disabled in the public production demo."
UNKNOWN_MSISDN = "+19995550000"


@pytest.fixture(autouse=True)
def clean_telecom_store():
    reset_telecom_store()
    yield
    reset_telecom_store()


def _provision(client, index: int) -> str:
    sub = SubscriberFactory.build(index, status=SubscriptionStatus.ACTIVE)
    created = client.post("/telecom/subscribers", json=sub.model_dump(mode="json"))
    assert created.status_code == 201
    return sub.msisdn


def _suspend(client, msisdn: str):
    return client.post(f"/telecom/subscribers/{msisdn}/status", json={"target_status": "suspended"})


def test_reset_returns_documented_body(client):
    response = client.post("/telecom/reset")

    assert response.status_code == 200
    assert response.json() == RESET_BODY


def test_reset_clears_provisioned_subscribers(client):
    msisdn = _provision(client, 7101)
    assert _suspend(client, msisdn).status_code == 200

    assert client.post("/telecom/reset").status_code == 200

    after = _suspend(client, msisdn)
    assert after.status_code == 404
    assert after.json()["detail"] == f"Subscriber {msisdn} not found"


def test_reset_is_idempotent(client):
    first = client.post("/telecom/reset")
    second = client.post("/telecom/reset")

    assert first.status_code == second.status_code == 200
    assert first.json() == second.json() == RESET_BODY


def test_reset_rejects_get(client):
    assert client.get("/telecom/reset").status_code == 405


def test_reset_is_denied_in_production_and_keeps_the_store(client, monkeypatch):
    msisdn = _provision(client, 7102)

    monkeypatch.setattr(settings, "environment", "production")
    ProductionSafetyMiddleware.reset_rate_limits()
    try:
        denied = client.post("/telecom/reset")
    finally:
        monkeypatch.setattr(settings, "environment", "development")
        ProductionSafetyMiddleware.reset_rate_limits()

    assert denied.status_code == 403
    assert denied.json()["detail"] == PROD_DENIED
    # The denied reset must not have cleared the line.
    assert _suspend(client, msisdn).status_code == 200


def test_status_change_for_unknown_subscriber_is_404(client):
    response = client.post(
        f"/telecom/subscribers/{UNKNOWN_MSISDN}/status", json={"target_status": "active"}
    )

    assert response.status_code == 404
    assert response.json()["detail"] == f"Subscriber {UNKNOWN_MSISDN} not found"


def test_status_change_with_unknown_target_state_is_422(client):
    msisdn = _provision(client, 7103)

    response = client.post(f"/telecom/subscribers/{msisdn}/status", json={"target_status": "PAUSED"})

    assert response.status_code == 422
    assert ["body", "target_status"] in [error["loc"] for error in response.json()["detail"]]


def test_sim_swap_for_unknown_subscriber_is_404(client):
    response = client.post(
        f"/telecom/subscribers/{UNKNOWN_MSISDN}/sim-swap",
        json={"new_iccid": "8931099999999999999", "new_imsi": "310260999999999"},
    )

    assert response.status_code == 404
    assert response.json()["detail"] == f"Subscriber {UNKNOWN_MSISDN} not found"
