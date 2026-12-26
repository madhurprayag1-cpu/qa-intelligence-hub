"""HTTP tests for GET /healthcare/appointments and for the FHIR check of the three POST routes.

Business rules pinned here:
- the list returns FHIR Appointment resources;
- a non-clinical user sees only appointments of patients they own;
- an admin sees every user's appointments;
- the list is a sensitive read and answers 404 in production;
- a user who owns no patients sees no one else's appointments (an empty list;
  roadmap P1-1, the old fail-open fallback to the in-memory store is gone);
- only a FHIR validation error answers 422; an error in our own code is a
  logged 500 that does not tell the caller to change the request;
- a 422 of the FHIR check names the field and the rule, never the sent value.
"""

import logging
import secrets

import pytest
from fastapi.testclient import TestClient

from app.core.auth import User
from app.core.config import settings
from app.core.errors import INTERNAL_ERROR_CODE
from app.core.production_safety import ProductionSafetyMiddleware
from app.main import app
from app.routers import healthcare as healthcare_router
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


def test_user_without_patients_sees_no_other_users_appointments(client, two_owners_appointments):
    """Roadmap P1-1: a user who owns no patients gets an empty list, never the
    unscoped in-memory store of every other user's appointments."""
    own_id, other_id = two_owners_appointments

    response = client.get("/healthcare/appointments", headers=auth_headers_for_user(NO_PATIENTS_USER))

    assert response.status_code == 200
    assert response.json() == []


FHIR_POST_ROUTES = [
    pytest.param("/healthcare/patients", "FHIRPatient", {"name": []}, id="patient"),
    pytest.param("/healthcare/observations", "FHIRObservation", {"status": "final"}, id="observation"),
    pytest.param("/healthcare/appointments", "FHIRAppointment", {"participant": []}, id="appointment"),
]


@pytest.mark.parametrize("path, model_name, invalid_body", FHIR_POST_ROUTES)
def test_an_invalid_fhir_resource_is_a_422(client, path, model_name, invalid_body):
    response = client.post(path, json=invalid_body, headers=auth_headers())

    assert response.status_code == 422, response.text
    assert "Contract Validation Failure" in response.json()["detail"][0]["msg"]


@pytest.mark.parametrize("path, model_name, invalid_body", FHIR_POST_ROUTES)
def test_a_code_error_in_the_fhir_check_is_a_logged_500(monkeypatch, caplog, path, model_name, invalid_body):
    class Broken:
        @staticmethod
        def model_validate(resource):
            raise AttributeError("synthetic code error")

    monkeypatch.setattr(healthcare_router, model_name, Broken)
    client = TestClient(app, raise_server_exceptions=False)

    with caplog.at_level(logging.ERROR, logger="qahub.errors"):
        response = client.post(path, json=invalid_body, headers=auth_headers())

    assert response.status_code == 500, response.text
    assert response.json()["error_code"] == INTERNAL_ERROR_CODE
    assert "synthetic code error" not in response.text
    logged = [record for record in caplog.records if record.name == "qahub.errors" and record.exc_info]
    assert [record.exc_info[0] for record in logged] == [AttributeError]


# A synthetic value put into each checked field. No answer may contain it.
MARKER = "Zq7Marker"

VALID_PATIENT = {"name": [{"family": "Test"}], "gender": "unknown", "birthDate": "1990-01-01"}
VALID_CODE = {"coding": [{"system": "http://loinc.org", "code": "8867-4"}]}
VALID_OBSERVATION = {
    "code": VALID_CODE,
    "subject": {"reference": "Patient/MRN-ECHO-1"},
    "effectiveDateTime": "2031-03-03T09:00:00Z",
}
VALID_APPOINTMENT = {
    "start": "2031-03-03T09:00:00Z",
    "end": "2031-03-03T09:30:00Z",
    "participant": [{"actor": {"reference": "Patient/MRN-ECHO-1"}}],
}


@pytest.mark.parametrize(
    "path, body, fields",
    [
        pytest.param(
            "/healthcare/patients", {**VALID_PATIENT, "birthDate": MARKER}, [["birthDate"]], id="patient-birth-date"
        ),
        pytest.param("/healthcare/patients", {**VALID_PATIENT, "gender": MARKER}, [["gender"]], id="patient-gender"),
        pytest.param(
            "/healthcare/patients",
            {**VALID_PATIENT, "name": [{"text": MARKER}]},
            [["name", 0, "family"]],
            id="patient-name-without-family",
        ),
        pytest.param(
            "/healthcare/patients",
            {"id": MARKER, "ssn_masked": MARKER, "telecom": [{"system": "phone", "value": MARKER}]},
            [["name"], ["gender"], ["birthDate"]],
            id="patient-missing-fields",
        ),
        pytest.param(
            "/healthcare/patients",
            {**VALID_PATIENT, "identifier": [{"system": MARKER, "value": [MARKER]}]},
            [["identifier", 0, "value"]],
            id="patient-identifier",
        ),
        pytest.param(
            "/healthcare/patients",
            {**VALID_PATIENT, "address": [{"line": [MARKER], "city": [MARKER]}]},
            [["address", 0, "city"]],
            id="patient-address",
        ),
        pytest.param(
            "/healthcare/observations", {**VALID_OBSERVATION, "status": MARKER}, [["status"]], id="observation-status"
        ),
        pytest.param(
            "/healthcare/observations",
            {**VALID_OBSERVATION, "valueQuantity": {"unit": MARKER}},
            [["valueQuantity", "value"]],
            id="observation-value",
        ),
        pytest.param(
            "/healthcare/observations",
            {**VALID_OBSERVATION, "subject": {"reference": "Patient/MRN-ECHO-1", MARKER: 5}},
            [["subject"]],
            id="observation-subject-key",
        ),
        pytest.param(
            "/healthcare/appointments", {**VALID_APPOINTMENT, "status": MARKER}, [["status"]], id="appointment-status"
        ),
        pytest.param(
            "/healthcare/appointments",
            {**VALID_APPOINTMENT, "participant": [{"actor": {"reference": MARKER}, "required": MARKER}]},
            [["participant", 0, "required"]],
            id="appointment-participant",
        ),
        pytest.param(
            "/healthcare/appointments",
            {**VALID_APPOINTMENT, "participant": [{"actor": {"reference": "Patient/MRN-ECHO-1", MARKER: 5}}]},
            [["participant", 0, "actor"]],
            id="appointment-actor-key",
        ),
        pytest.param("/healthcare/appointments", {**VALID_APPOINTMENT, "start": MARKER}, [["start"]], id="start-time"),
    ],
)
def test_a_fhir_422_names_the_field_and_the_rule_but_not_the_value(client, path, body, fields):
    response = client.post(path, json=body, headers=auth_headers())

    assert response.status_code == 422, response.text
    assert MARKER not in response.text
    errors = response.json()["detail"]
    assert [error["loc"] for error in errors] == [["body", *field] for field in fields]
    for error in errors:
        assert set(error) == {"loc", "msg", "type"}
        heading, _, rule = error["msg"].partition("Contract Validation Failure: ")
        assert heading.startswith("FHIR R4 ") and rule


def test_many_unknown_reference_keys_give_one_error(client):
    subject = {"reference": "Patient/MRN-ECHO-1", **{f"{MARKER}{number}": number for number in range(500)}}

    response = client.post(
        "/healthcare/observations", json={**VALID_OBSERVATION, "subject": subject}, headers=auth_headers()
    )

    assert response.status_code == 422, response.text
    assert MARKER not in response.text
    assert [error["loc"] for error in response.json()["detail"]] == [["body", "subject"]]
