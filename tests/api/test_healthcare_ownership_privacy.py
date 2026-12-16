"""Healthcare ownership, fail-closed lists and patient privacy.

Roadmap P1-1 (no fail-open fallbacks), P1-2 (ownership on every read and
write), gap review M3 (scoped, paginated lists) and M4 (privacy and an erase
path). Each test failed on the code before this change.
"""

import secrets

import pytest
from sqlalchemy.exc import OperationalError

from app.core.auth import User
from app.db.database import get_db
from app.main import app
from app.models.healthcare import HealthcareObservationModel, HealthcarePatientModel
from app.routers.healthcare import reset_healthcare_store
from tests.conftest import auth_headers, auth_headers_for_user

OWNER = User(id=98101, email="hc-owner@example.test", name="HC Owner", role="passenger")
STRANGER = User(id=98102, email="hc-stranger@example.test", name="HC Stranger", role="passenger")
LONER = User(id=98103, email="hc-loner@example.test", name="HC Loner", role="passenger")
ADMIN = auth_headers("admin@qahub.io")
# The demo's clinician role. Identity comes only from a signed token (roadmap
# P1-6), never from X-User-Role / X-User-Id headers.
PRACTITIONER = auth_headers_for_user(
    User(id=98199, email="hc-practitioner@example.test", name="HC Practitioner", role="practitioner")
)


@pytest.fixture(autouse=True)
def clean_store():
    reset_healthcare_store()
    yield
    reset_healthcare_store()


def _mrn(prefix: str = "MRN-PRIV") -> str:
    return f"{prefix}-{secrets.token_hex(4).upper()}"


def _create_patient(client, user: User, mrn: str, **extra) -> dict:
    body = {
        "resourceType": "Patient",
        "id": mrn,
        "active": True,
        "name": [{"family": "Privacy", "given": ["Pat"]}],
        "gender": "female",
        "birthDate": "1984-02-29",
        "telecom": [
            {"system": "email", "value": f"{mrn.lower()}@example.test"},
            {"system": "phone", "value": "+1 555 010 4242"},
        ],
        "ssn_raw": "123-45-6789",
        **extra,
    }
    response = client.post("/healthcare/patients", json=body, headers=auth_headers_for_user(user))
    assert response.status_code == 201, response.text
    return response.json()


def _observation(mrn: str) -> dict:
    return {
        "resourceType": "Observation",
        "id": f"OBS-PRIV-{secrets.token_hex(4).upper()}",
        "status": "final",
        "code": {"coding": [{"system": "http://loinc.org", "code": "8867-4", "display": "Heart rate"}]},
        "subject": {"reference": f"Patient/{mrn}"},
        "effectiveDateTime": "2026-10-01T10:00:00Z",
        "valueQuantity": {"value": 70.0, "unit": "beats/min", "code": "/min", "system": "http://unitsofmeasure.org"},
    }


def _appointment(mrn: str) -> dict:
    tag = secrets.token_hex(4).upper()
    return {
        "resourceType": "Appointment",
        "id": f"APPT-PRIV-{tag}",
        "status": "booked",
        "start": "2032-01-05T09:00:00Z",
        "end": "2032-01-05T09:30:00Z",
        "participant": [
            {"actor": {"reference": f"Patient/{mrn}"}, "status": "accepted"},
            {"actor": {"reference": f"Practitioner/DR-PRIV-{tag}"}, "status": "accepted"},
        ],
    }


def _list_all(client, path: str, headers: dict, **params) -> list:
    """Pages through a list endpoint with the maximum page size."""
    items, offset = [], 0
    while True:
        response = client.get(path, headers=headers, params={**params, "limit": 200, "offset": offset})
        assert response.status_code == 200, response.text
        page = response.json()
        items.extend(page)
        if len(page) < 200:
            return items
        offset += 200


# --- Privacy (M4 / threat model F1, F2) ---------------------------------------------------


def test_raw_ssn_is_never_returned_by_create_or_read(client):
    mrn = _mrn()
    created = _create_patient(client, OWNER, mrn)
    read = client.get(f"/healthcare/patients/{mrn}", headers=auth_headers_for_user(OWNER))

    assert read.status_code == 200
    for body, text in ((created, str(created)), (read.json(), read.text)):
        assert "ssn_raw" not in body
        assert body["ssn_masked"] == "***-**-6789"
        assert "123-45-6789" not in text and "123456789" not in text


def test_patient_record_holds_masked_phone_and_ssn_only(client, db_session):
    mrn = _mrn()
    _create_patient(client, OWNER, mrn)

    row = db_session.get(HealthcarePatientModel, mrn)
    assert row.ssn_masked == "***-**-6789"
    assert row.phone_masked == "***-***-4242"


def test_patient_list_sends_no_email_and_hides_birth_date_from_non_owner_clinicians(client):
    mrn = _mrn()
    _create_patient(client, OWNER, mrn)

    def row_for(headers):
        rows = [p for p in _list_all(client, "/healthcare/patients", headers) if p["id"] == mrn]
        assert len(rows) == 1
        return rows[0]

    owner_row = row_for(auth_headers_for_user(OWNER))
    admin_row = row_for(ADMIN)
    clinician_row = row_for(PRACTITIONER)

    for row in (owner_row, admin_row, clinician_row):
        assert "email" not in row
        assert {"id", "mrn", "first_name", "last_name", "gender", "status"} <= set(row)
    assert owner_row["dob"] == admin_row["dob"] == "1984-02-29"
    assert owner_row["phone"] == "***-***-4242"
    assert not {"dob", "phone", "owner_user_id"} & set(clinician_row)


def test_assigned_clinician_still_reads_the_full_record(client):
    mrn = _mrn()
    _create_patient(client, OWNER, mrn)

    response = client.get(f"/healthcare/patients/{mrn}", headers=PRACTITIONER)

    assert response.status_code == 200
    assert response.json()["birthDate"] == "1984-02-29"


# --- Fail-closed lists (P1-1) --------------------------------------------------------------


def test_user_with_no_patients_gets_empty_lists(client):
    mrn = _mrn()
    _create_patient(client, OWNER, mrn)
    assert (
        client.post(
            "/healthcare/observations", json=_observation(mrn), headers=auth_headers_for_user(OWNER)
        ).status_code
        == 201
    )
    loner = auth_headers_for_user(LONER)

    for path in ("/healthcare/patients", "/healthcare/observations", "/healthcare/appointments"):
        response = client.get(path, headers=loner)
        assert response.status_code == 200, path
        assert response.json() == [], path


class _BrokenSession:
    """A session whose every query fails like a database outage."""

    def _fail(self, *args, **kwargs):
        raise OperationalError("SELECT 1", {}, Exception("database is down"))

    query = get = execute = _fail

    def rollback(self):
        pass

    def close(self):
        pass


@pytest.fixture
def database_down():
    previous = app.dependency_overrides.get(get_db)
    app.dependency_overrides[get_db] = lambda: _BrokenSession()
    yield
    if previous is None:
        app.dependency_overrides.pop(get_db, None)
    else:
        app.dependency_overrides[get_db] = previous


@pytest.mark.parametrize(
    "path",
    ["/healthcare/patients", "/healthcare/observations", "/healthcare/appointments", "/healthcare/patients/MRN-X"],
)
def test_database_error_answers_503_not_another_users_data(client, database_down, path):
    response = client.get(path, headers=ADMIN)

    assert response.status_code == 503
    assert response.json() == {"detail": "Healthcare records are temporarily unavailable. Retry later."}


# --- Ownership (P1-2, M3) ------------------------------------------------------------------


def test_observations_without_patient_id_are_scoped_to_the_callers_patients(client):
    mrn = _mrn()
    _create_patient(client, OWNER, mrn)
    obs = _observation(mrn)
    assert client.post("/healthcare/observations", json=obs, headers=auth_headers_for_user(OWNER)).status_code == 201

    def ids(headers):
        return {o["id"] for o in _list_all(client, "/healthcare/observations", headers)}

    assert obs["id"] in ids(auth_headers_for_user(OWNER))
    assert obs["id"] not in ids(auth_headers_for_user(STRANGER))
    assert obs["id"] in ids(ADMIN)
    assert obs["id"] in ids(PRACTITIONER)


def test_non_owner_cannot_read_another_patients_observations(client):
    mrn = _mrn()
    _create_patient(client, OWNER, mrn)

    response = client.get(
        "/healthcare/observations", params={"patient_id": mrn}, headers=auth_headers_for_user(STRANGER)
    )

    assert response.status_code == 404


def test_non_owner_cannot_write_observations_or_appointments_for_a_patient(client, db_session):
    mrn = _mrn()
    _create_patient(client, OWNER, mrn)
    obs, appt = _observation(mrn), _appointment(mrn)
    stranger = auth_headers_for_user(STRANGER)

    assert client.post("/healthcare/observations", json=obs, headers=stranger).status_code == 404
    assert client.post("/healthcare/appointments", json=appt, headers=stranger).status_code == 404
    assert db_session.get(HealthcareObservationModel, obs["id"]) is None
    owner_appts = _list_all(client, "/healthcare/appointments", auth_headers_for_user(OWNER))
    assert appt["id"] not in {a["id"] for a in owner_appts}


def test_non_owner_cannot_overwrite_a_patient_by_reposting_its_mrn(client, db_session):
    mrn = _mrn()
    _create_patient(client, OWNER, mrn)

    response = client.post(
        "/healthcare/patients",
        json={
            "resourceType": "Patient",
            "id": mrn,
            "name": [{"family": "Hijack", "given": ["X"]}],
            "gender": "male",
            "birthDate": "2000-01-01",
        },
        headers=auth_headers_for_user(STRANGER),
    )

    assert response.status_code == 404
    db_session.expire_all()
    row = db_session.get(HealthcarePatientModel, mrn)
    assert row.family_name == "Privacy" and row.owner_user_id == OWNER.id


def test_observation_without_a_patient_reference_is_rejected(client):
    body = _observation("unused")
    body["subject"] = {}

    response = client.post("/healthcare/observations", json=body, headers=auth_headers_for_user(OWNER))

    assert response.status_code == 422


# --- Pagination (M3) -----------------------------------------------------------------------


def test_lists_are_paginated_default_50_max_200(client):
    user = User(id=10**6 + secrets.randbelow(10**6), email="hc-many@example.test", name="Many", role="passenger")
    headers = auth_headers_for_user(user)
    tag = secrets.token_hex(3).upper()
    for n in range(51):
        _create_patient(client, user, f"MRN-PAGE-{tag}-{n:03d}")

    assert len(client.get("/healthcare/patients", headers=headers).json()) == 50
    assert len(client.get("/healthcare/patients", headers=headers, params={"limit": 200}).json()) == 51
    tail = client.get("/healthcare/patients", headers=headers, params={"offset": 50}).json()
    assert [p["id"] for p in tail] == [f"MRN-PAGE-{tag}-050"]
    for path in ("/healthcare/patients", "/healthcare/observations", "/healthcare/appointments"):
        assert client.get(path, headers=headers, params={"limit": 201}).status_code == 422, path
        assert client.get(path, headers=headers, params={"limit": 0}).status_code == 422, path
        assert client.get(path, headers=headers, params={"offset": -1}).status_code == 422, path


# --- Erase path (M4) -----------------------------------------------------------------------


def test_owner_erases_their_patients_personal_data(client, db_session):
    mrn = _mrn()
    _create_patient(client, OWNER, mrn)
    obs = _observation(mrn)
    assert client.post("/healthcare/observations", json=obs, headers=auth_headers_for_user(OWNER)).status_code == 201

    response = client.delete(f"/healthcare/patients/{mrn}/personal-data", headers=auth_headers_for_user(OWNER))

    assert response.status_code == 200
    assert response.json()["id"] == mrn
    db_session.expire_all()
    row = db_session.get(HealthcarePatientModel, mrn)
    assert (row.family_name, row.given_names, row.birth_date) == ("", [], "")
    assert (row.email, row.phone_masked, row.ssn_masked, row.gender) == (None, None, None, "unknown")
    record = client.get(f"/healthcare/patients/{mrn}", headers=auth_headers_for_user(OWNER)).json()
    assert record["name"] == [{"family": "", "given": []}] and record["telecom"] == []
    assert record["birthDate"] == "" and record["ssn_masked"] is None
    # Clinical records stay linked to the MRN; erasing twice is harmless.
    assert db_session.get(HealthcareObservationModel, obs["id"]) is not None
    again = client.delete(f"/healthcare/patients/{mrn}/personal-data", headers=auth_headers_for_user(OWNER))
    assert again.status_code == 200


def test_admin_may_erase_but_nobody_else(client):
    mrn = _mrn()
    _create_patient(client, OWNER, mrn)
    path = f"/healthcare/patients/{mrn}/personal-data"

    assert client.delete(path, headers=auth_headers_for_user(STRANGER)).status_code == 404
    assert client.delete(path, headers=auth_headers("qa@qahub.io")).status_code == 404
    assert client.delete(path, headers=PRACTITIONER).status_code == 404  # a clinician may read, not erase
    assert client.delete(path).status_code == 401
    assert (
        client.get(f"/healthcare/patients/{mrn}", headers=auth_headers_for_user(OWNER)).json()["birthDate"]
        == "1984-02-29"
    )
    assert client.delete(path, headers=ADMIN).status_code == 200
    assert client.delete("/healthcare/patients/MRN-NOPE-404/personal-data", headers=ADMIN).status_code == 404
