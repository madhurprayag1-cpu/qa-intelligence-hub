"""Booking and payment ownership checks for every role (roadmap P1-2).

Before the fix only the passenger role was stopped from acting on another
user's booking, so qa_engineer and release_manager could cancel or pay any
booking and release_manager could read any booking and payment. Now every
handler calls assert_owner_or_role: the owner and admin may do everything,
qa_engineer may only read (support / verification persona), and everyone
else gets the same 404 as for a booking that does not exist.
"""

import pytest
from fastapi.testclient import TestClient

from app.core.auth import DEMO_USERS, User
from tests.conftest import auth_headers, auth_headers_for_user
from tests.helpers.flights import future_flights

OWNER = User(id=8101, email="ownership-owner@example.test", name="Ownership Owner", role="passenger")
OTHER_PASSENGER = User(id=8102, email="ownership-other@example.test", name="Other Passenger", role="passenger")

NOT_FOUND = {"detail": "Booking not found"}


def _headers(identity: str) -> dict[str, str]:
    if identity == "other_passenger":
        return auth_headers_for_user(OTHER_PASSENGER)
    email = next(email for email, rec in DEMO_USERS.items() if rec["role"] == identity)
    return auth_headers(email)


def _booking(client: TestClient) -> dict:
    flights = future_flights()
    flight = max(flights, key=lambda f: f.get("available_seats", 0))
    response = client.post(
        "/bookings",
        headers=auth_headers_for_user(OWNER),
        json={
            "flight_id": flight["id"],
            "passenger_name": "Ownership Owner",
            "passenger_email": "ownership-owner@example.com",
            "seats": 1,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def _paid_booking(client: TestClient) -> dict:
    booking = _booking(client)
    response = client.post(
        "/payments",
        headers=auth_headers_for_user(OWNER),
        json={"booking_id": booking["id"], "method": "CREDIT_CARD"},
    )
    assert response.status_code == 201, response.text
    return booking


def _owner_view(client: TestClient, booking_id: int) -> dict:
    response = client.get(f"/bookings/{booking_id}", headers=auth_headers_for_user(OWNER))
    assert response.status_code == 200, response.text
    return response.json()


def _owner_payment(client: TestClient, booking_id: int):
    return client.get(f"/payments/{booking_id}", headers=auth_headers_for_user(OWNER))


NON_OWNER_READERS_DENIED = ("release_manager", "other_passenger")
NON_OWNER_WRITERS_DENIED = ("qa_engineer", "release_manager", "other_passenger")


@pytest.mark.requirement("REQ-AUTHZ-001")
@pytest.mark.parametrize("identity", NON_OWNER_READERS_DENIED)
def test_non_owner_cannot_read_booking_by_id(client: TestClient, identity: str):
    booking = _booking(client)
    response = client.get(f"/bookings/{booking['id']}", headers=_headers(identity))
    assert response.status_code == 404, response.text
    assert response.json()["detail"] == NOT_FOUND["detail"]


@pytest.mark.requirement("REQ-AUTHZ-001")
@pytest.mark.parametrize("identity", NON_OWNER_READERS_DENIED)
def test_non_owner_cannot_read_booking_by_reference(client: TestClient, identity: str):
    booking = _booking(client)
    response = client.get(f"/bookings/reference/{booking['reference']}", headers=_headers(identity))
    assert response.status_code == 404, response.text
    assert response.json()["detail"] == NOT_FOUND["detail"]


@pytest.mark.requirement("REQ-AUTHZ-001")
@pytest.mark.parametrize("identity", NON_OWNER_READERS_DENIED)
def test_non_owner_cannot_read_payment(client: TestClient, identity: str):
    booking = _paid_booking(client)
    response = client.get(f"/payments/{booking['id']}", headers=_headers(identity))
    assert response.status_code == 404, response.text
    assert response.json()["detail"] == NOT_FOUND["detail"]


@pytest.mark.requirement("REQ-AUTHZ-001")
@pytest.mark.parametrize("identity", NON_OWNER_WRITERS_DENIED)
def test_non_owner_cannot_cancel_booking(client: TestClient, identity: str):
    booking = _booking(client)
    response = client.post(f"/bookings/{booking['id']}/cancel", headers=_headers(identity))
    assert response.status_code == 404, response.text
    assert response.json()["detail"] == NOT_FOUND["detail"]
    assert _owner_view(client, booking["id"])["status"] == "CONFIRMED"


@pytest.mark.requirement("REQ-AUTHZ-001")
@pytest.mark.parametrize("identity", NON_OWNER_WRITERS_DENIED)
def test_non_owner_cannot_pay_booking(client: TestClient, identity: str):
    booking = _booking(client)
    response = client.post(
        "/payments",
        headers=_headers(identity),
        json={"booking_id": booking["id"], "method": "CREDIT_CARD"},
    )
    assert response.status_code == 404, response.text
    assert response.json()["detail"] == NOT_FOUND["detail"]
    assert _owner_view(client, booking["id"])["status"] == "CONFIRMED"
    assert _owner_payment(client, booking["id"]).status_code == 404


@pytest.mark.requirement("REQ-AUTHZ-001")
@pytest.mark.parametrize("identity", NON_OWNER_WRITERS_DENIED)
def test_non_owner_learns_nothing_from_payment_state(client: TestClient, identity: str):
    """A paid booking answers a non-owner 404, not the 409 "already paid" the owner gets."""
    booking = _paid_booking(client)
    response = client.post(
        "/payments",
        headers=_headers(identity),
        json={"booking_id": booking["id"], "method": "CREDIT_CARD"},
    )
    assert response.status_code == 404, response.text


@pytest.mark.requirement("REQ-AUTHZ-001")
@pytest.mark.parametrize("identity", NON_OWNER_WRITERS_DENIED)
def test_non_owner_denial_matches_missing_booking(client: TestClient, identity: str):
    """Same status and body for "not yours" and "does not exist": ids cannot be probed."""
    missing = client.get("/bookings/999999999", headers=_headers(identity))
    if identity == "qa_engineer":
        missing = client.post("/bookings/999999999/cancel", headers=_headers(identity))
        foreign = client.post(f"/bookings/{_booking(client)['id']}/cancel", headers=_headers(identity))
    else:
        foreign = client.get(f"/bookings/{_booking(client)['id']}", headers=_headers(identity))
    assert (foreign.status_code, foreign.json()) == (missing.status_code, missing.json()) == (404, NOT_FOUND)


@pytest.mark.requirement("REQ-AUTHZ-001")
def test_qa_engineer_can_read_any_booking_and_payment(client: TestClient):
    booking = _paid_booking(client)
    headers = _headers("qa_engineer")
    assert client.get(f"/bookings/{booking['id']}", headers=headers).status_code == 200
    assert client.get(f"/bookings/reference/{booking['reference']}", headers=headers).status_code == 200
    payment = client.get(f"/payments/{booking['id']}", headers=headers)
    assert payment.status_code == 200
    assert payment.json()["booking_id"] == booking["id"]


@pytest.mark.requirement("REQ-AUTHZ-001")
def test_admin_can_pay_and_cancel_any_booking(client: TestClient):
    booking = _booking(client)
    headers = _headers("admin")
    paid = client.post("/payments", headers=headers, json={"booking_id": booking["id"], "method": "CREDIT_CARD"})
    assert paid.status_code == 201, paid.text
    cancelled = client.post(f"/bookings/{booking['id']}/cancel", headers=headers)
    assert cancelled.status_code == 200, cancelled.text
    assert cancelled.json()["refund_status"] == "REFUNDED"


@pytest.mark.requirement("REQ-AUTHZ-001")
def test_owner_can_read_pay_and_cancel_own_booking(client: TestClient):
    booking = _booking(client)
    owner = auth_headers_for_user(OWNER)
    assert client.get(f"/bookings/{booking['id']}", headers=owner).status_code == 200
    assert client.get(f"/bookings/reference/{booking['reference']}", headers=owner).status_code == 200
    paid = client.post("/payments", headers=owner, json={"booking_id": booking["id"], "method": "CREDIT_CARD"})
    assert paid.status_code == 201, paid.text
    assert client.get(f"/payments/{booking['id']}", headers=owner).status_code == 200
    assert client.post(f"/bookings/{booking['id']}/cancel", headers=owner).status_code == 200


@pytest.mark.requirement("REQ-AUTHZ-001")
def test_idempotency_replay_does_not_bypass_ownership(client: TestClient):
    """Idempotency keys are per user: a non-owner reusing the owner's key is still denied."""
    booking = _booking(client)
    body = {"booking_id": booking["id"], "method": "CREDIT_CARD"}
    key = {"Idempotency-Key": f"ownership-{booking['id']}"}
    owner_pay = client.post("/payments", headers={**auth_headers_for_user(OWNER), **key}, json=body)
    assert owner_pay.status_code == 201, owner_pay.text
    replay = client.post("/payments", headers={**_headers("release_manager"), **key}, json=body)
    assert replay.status_code == 404, replay.text
    assert "Idempotent-Replayed" not in replay.headers
