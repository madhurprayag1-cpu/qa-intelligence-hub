"""HTTP tests for GET /healthcare/appointments (no test called this route with GET).

Business rules pinned here:
- the list returns FHIR Appointment resources;
- a non-clinical user sees only appointments of patients they own;
- an admin sees every user's appointments;
- the list is a sensitive read and answers 404 in production;
- a user who owns no patients should see no one else's appointments, but
  currently sees them all (known gap, pinned by
  test_known_gap_user_without_patients_sees_other_users_appointments).
"""
import secrets

import pytest

from app.core.auth import User
from app.core.config import settings
from app.core.production_safety import ProductionSafetyMiddleware
from app.routers.healthcare import reset_healthcare_store
from domains.healthcare.factories import AppointmentFactory
from tests.conftest import auth_headers, auth_headers_for_user

OTHER_USER = User(id=97001, email="s7-other@example.test", name="S7 Other", role="passenger")
NO_PATIENTS_USER = User(id=97002, email="s7-nobody@example.test", name="S7 Nobody", role="passenger")


@pytest.fixture(autouse=True)
def clean_healthcare_store():
    reset_healthcare_store()
    yield
    reset_healthcare_store()


@pytest.fixture
def two_owners_appointments(client):
    """One appointment owned by the demo passenger, one by another user."""
    tag = secrets.token_hex(3).upper()
    own = AppointmentFactory.build(
        patient_id=f"MRN-S7-OWN-{tag}", practitioner_id=f"PRAC-S7-A-{tag}", start_time="2031-03-03T09:00:00"
    )
    other = AppointmentFactory.build(
        patient_id=f"MRN-S7-OTHER-{tag}", practitioner_id=f"PRAC-S7-B-{tag}", start_time="2031-03-03T09:00:00"
    )
    assert client.post("/healthcare/appointments", json=own, headers=auth_headers()).status_code == 201
    assert (
        client.post("/healthcare/appointments", json=other, headers=auth_headers_for_user(OTHER_USER)).status_code
        == 201
    )
    return own["id"], other["id"]


def _ids(response) -> set:
    return {item["id"] for item in response.json()}


def test_list_returns_fhir_appointments_scoped_to_the_owner(client, two_owners_appointments):
    own_id, other_id = two_owners_appointments

    response = client.get("/healthcare/appointments", headers=auth_headers())

    assert response.status_code == 200
    items = response.json()
    assert isinstance(items, list)
    mine = next(item for item in items if item["id"] == own_id)
    assert mine["resourceType"] == "Appointment"
    assert {"id", "status", "start", "end", "participant"} <= set(mine)
    assert other_id not in _ids(response)


def test_admin_sees_every_owners_appointments(client, two_owners_appointments):
    own_id, other_id = two_owners_appointments

    response = client.get("/healthcare/appointments", headers=auth_headers("admin@qahub.io"))

    assert response.status_code == 200
    assert {own_id, other_id} <= _ids(response)


def test_list_is_hidden_in_production(client, monkeypatch):
    monkeypatch.setattr(settings, "environment", "production")
    ProductionSafetyMiddleware.reset_rate_limits()

    response = client.get("/healthcare/appointments", headers=auth_headers("admin@qahub.io"))

    assert response.status_code == 404


def test_known_gap_user_without_patients_sees_other_users_appointments(
    client, two_owners_appointments
):
    """KNOWN GAP (fail-open list, roadmap P1-1 family): list_appointments falls
    back to the unscoped in-memory _APPOINTMENT_STORE when the scoped DB query
    returns no rows, so a user who owns no patients receives every other user's
    appointments. The correct behaviour is an empty list."""
    own_id, other_id = two_owners_appointments

    response = client.get("/healthcare/appointments", headers=auth_headers_for_user(NO_PATIENTS_USER))

    assert response.status_code == 200
    assert {own_id, other_id} <= _ids(response), (
        "Known gap changed: a user who owns no patients no longer receives other users' "
        "appointments. When this fails the bug is fixed: flip this test to assert the "
        "correct behaviour (none of the other users' appointments are returned) and drop "
        "'known_gap' from its name."
    )
