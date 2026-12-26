"""Malformed healthcare values get a 422 that names the field, never a 500 or a 503.

Three kinds of value used to pass the FHIR check and fail later: a null display
in an observation code, a date-time whose UTC time is outside the years 1 to
9999, and an ID with a NUL character. The same values answer the same way on
PostgreSQL and SQLite, because the router checks them before the database does.
"""

import secrets

import pytest

from tests.conftest import auth_headers

ADMIN = auth_headers("admin@qahub.io")
BEFORE_YEAR_1 = "0001-01-01T00:00:00+14:00"
AFTER_YEAR_9999 = "9999-12-31T23:59:59-01:00"
NUL_ID = "MRN-\x00NUL"


def _observation(**changes) -> dict:
    return {
        "resourceType": "Observation",
        "status": "final",
        "code": {"coding": [{"system": "http://loinc.org", "code": "8867-4", "display": "Heart rate"}]},
        "subject": {"reference": f"Patient/MRN-MV-{secrets.token_hex(4).upper()}"},
        "effectiveDateTime": "2026-05-01T10:00:00Z",
        "valueQuantity": {"value": 72, "unit": "beats/min"},
        **changes,
    }


def _appointment(patient: str = "Patient/MRN-MV-1", practitioner: str = "Practitioner/DR-MV-1", **changes) -> dict:
    return {
        "resourceType": "Appointment",
        "status": "booked",
        "start": "2026-05-01T10:00:00Z",
        "end": "2026-05-01T10:30:00Z",
        "participant": [
            {"actor": {"reference": patient}, "status": "accepted"},
            {"actor": {"reference": practitioner}, "status": "accepted"},
        ],
        **changes,
    }


def _patient(**changes) -> dict:
    return {
        "resourceType": "Patient",
        "name": [{"family": "Malformed", "given": ["Test"]}],
        "gender": "unknown",
        "birthDate": "1990-01-01",
        **changes,
    }


def _post(client, route: str, body: dict):
    return client.post(f"/healthcare/{route}", json=body, headers=ADMIN)


def _assert_422_at(response, *loc) -> None:
    assert response.status_code == 422, response.text
    [error] = response.json()["detail"]
    assert set(error) == {"loc", "msg", "type"}
    assert error["loc"] == list(loc)
    assert "\x00" not in error["msg"]


def test_null_code_display_is_422(client):
    coding = {"system": "http://loinc.org", "code": "8867-4", "display": None}
    response = _post(client, "observations", _observation(code={"coding": [coding]}))
    _assert_422_at(response, "body", "code", "coding", 0, "display")


def test_code_without_a_display_is_still_stored(client):
    coding = {"system": "http://loinc.org", "code": "8867-4"}
    assert _post(client, "observations", _observation(code={"coding": [coding]})).status_code == 201


@pytest.mark.parametrize("value", [BEFORE_YEAR_1, AFTER_YEAR_9999])
def test_observation_time_without_a_utc_date_is_422(client, value):
    _assert_422_at(_post(client, "observations", _observation(effectiveDateTime=value)), "body", "effectiveDateTime")


@pytest.mark.parametrize("field, value", [("start", BEFORE_YEAR_1), ("end", AFTER_YEAR_9999)])
def test_appointment_time_without_a_utc_date_is_422(client, field, value):
    _assert_422_at(_post(client, "appointments", _appointment(**{field: value})), "body", field)


def test_first_and_last_utc_dates_are_still_accepted(client):
    for value in ("0001-01-01T00:00:00Z", "9999-12-31T23:59:59Z"):
        assert _post(client, "observations", _observation(effectiveDateTime=value)).status_code == 201


@pytest.mark.parametrize(
    "route, body, loc",
    [
        ("patients", _patient(id=NUL_ID), ("body", "id")),
        ("observations", _observation(subject={"reference": f"Patient/{NUL_ID}"}), ("body", "subject", "reference")),
        ("observations", _observation(subject={"display": "x"}, patient_id=NUL_ID), ("body", "patient_id")),
        ("appointments", _appointment(patient=f"Patient/{NUL_ID}"), ("body", "participant", 0, "actor", "reference")),
        (
            "appointments",
            _appointment(practitioner="Practitioner/\x00"),
            ("body", "participant", 1, "actor", "reference"),
        ),
    ],
    ids=["patient-id", "subject-reference", "patient_id", "appointment-patient", "appointment-practitioner"],
)
def test_nul_in_a_body_id_is_422(client, route, body, loc):
    _assert_422_at(_post(client, route, body), *loc)


@pytest.mark.parametrize(
    "method, path, loc",
    [
        ("GET", "/healthcare/patients/MRN-%00", ("path", "patient_id")),
        ("DELETE", "/healthcare/patients/MRN-%00/personal-data", ("path", "patient_id")),
        ("GET", "/healthcare/observations?patient_id=MRN-%00", ("query", "patient_id")),
    ],
)
def test_nul_in_a_url_id_is_422(client, method, path, loc):
    _assert_422_at(client.request(method, path, headers=ADMIN), *loc)
