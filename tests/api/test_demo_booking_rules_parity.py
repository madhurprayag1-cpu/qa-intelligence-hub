"""The browser-only demo booking (frontend/src/airline/demoRules.json) must follow the backend's real rules."""

import json
from pathlib import Path

import pytest
from tests.conftest import authenticated
from tests.helpers.flights import future_flights

RULES = json.loads((Path(__file__).resolve().parents[2] / "frontend/src/airline/demoRules.json").read_text())


def _book(client, **extra) -> dict:
    flights = [f for f in future_flights() if f.get("available_seats", 0) > 2]
    with authenticated(client):
        resp = client.post(
            "/bookings",
            json={
                "flight_id": flights[0]["id"],
                "passenger_name": "Demo Parity",
                "passenger_email": "parity@example.com",
                "seats": 1,
                "payment_method": "CREDIT_CARD_3DS",
                **extra,
            },
        )
    assert resp.status_code == 201
    return resp.json()


@pytest.mark.requirement("REQ-ANC-001")
def test_demo_ancillary_prices_match_the_backend_catalog(client):
    catalog = client.get("/bookings/ancillaries/catalog").json()
    for group in ("baggage", "seats", "meals"):
        backend = {o["id"]: (o["name"], o["price"]) for o in catalog[group]}
        demo = {o["id"]: (o["name"], o["price"]) for o in RULES["ancillaries"][group]}
        assert demo == backend, group


@pytest.mark.requirement("REQ-PAY-001")
@pytest.mark.parametrize("result", sorted(RULES["threeDsOutcomes"]))
def test_demo_3ds_outcomes_match_the_backend(client, result):
    expected = RULES["threeDsOutcomes"][result]
    booking = _book(client)
    with authenticated(client):
        paid = client.post(
            "/payments",
            json={"booking_id": booking["id"], "method": "CREDIT_CARD_3DS", "three_ds_result": result},
        )
        after = client.get(f"/bookings/{booking['id']}").json()
    assert paid.status_code == 201
    body = paid.json()
    assert body["status"] == expected["status"]
    assert body["authorization_status"] == expected["authorization_status"]
    assert body["failure_code"] == expected["failure_code"]
    assert body["failure_reason"] == expected["failure_reason"]
    assert after["status"] == expected["booking_status"]


@pytest.mark.requirement("REQ-PAY-001")
def test_demo_direct_payment_matches_the_backend(client):
    booking = _book(client, payment_method="UPI")
    with authenticated(client):
        paid = client.post("/payments", json={"booking_id": booking["id"], "method": "UPI"})
        after = client.get(f"/bookings/{booking['id']}").json()
    rule = RULES["directPayment"]
    assert (paid.json()["status"], paid.json()["authorization_status"], after["status"]) == (
        rule["status"],
        rule["authorization_status"],
        rule["booking_status"],
    )
