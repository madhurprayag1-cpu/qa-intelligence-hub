"""Healthcare write contract, IDs, defect hooks and input caps.

- P1-2: the three POST routes take typed (FHIR-shaped) bodies instead of a bare
  ``Dict[str, Any]``. Every field stays optional, so the handler's FHIR
  validation still answers the same 422 messages, and extra FHIR keys are
  still accepted and echoed.
- P1-3: IDs the server makes are random and checked against the database, not
  ``len(in-memory store) + 1``. A cold start (empty store) never reuses an ID,
  so a new patient can no longer overwrite another user's row.
- P2-1: ``resolve_defect()`` maps X-Simulate-Defect to exactly one registry
  defect: its key or its own DEF-HC code. DEF-HC-003 and DEF-HC-004 no longer
  fire two defects each, and DEF-HC-005 no longer bypasses the FHIR schema.
- P2-9: text, list and body sizes are capped (422 past the cap).
- P2-11: the three POST routes declare a response_model.
"""

import json
import re
import secrets

import pytest
from sqlalchemy import delete

from app.db.database import SessionLocal
from app.main import app
from app.models.healthcare import (
    HealthcareAppointmentModel,
    HealthcareObservationModel,
    HealthcarePatientModel,
)
from app.routers import healthcare as healthcare_router
from app.schemas import healthcare as healthcare_schemas
from domains.healthcare.defects import HEALTHCARE_DEFECT_REGISTRY, HealthcareDefectType
from tests.conftest import auth_headers, ensure_user_row

ADMIN = auth_headers("admin@qahub.io")
PASSENGER = auth_headers("passenger@qahub.io")

# The IDs the old len(store) + 1 counter handed out first after every cold start.
OLD_FIRST_PATIENT_ID = "MRN-HC-000001"
OLD_FIRST_OBSERVATION_ID = "OBS-000001"
OLD_FIRST_APPOINTMENT_ID = "APPT-HC-000001"


@pytest.fixture(autouse=True)
def clean_store():
    healthcare_router.reset_healthcare_store()
    yield
    healthcare_router.reset_healthcare_store()


def _tag() -> str:
    return secrets.token_hex(4).upper()


def _patient(mrn=None, **overrides) -> dict:
    """The payload HealthcareView sends (no id), plus overrides."""
    body = {
        "resourceType": "Patient",
        "name": [{"family": "Typed", "given": ["Body"]}],
        "gender": "female",
        "birthDate": "1990-04-01",
        "telecom": [
            {"system": "phone", "value": "+1 555 010 4242"},
            {"system": "email", "value": "typed.body@example.test"},
        ],
        "ssn_raw": "123-45-6789",
    }
    if mrn:
        body["id"] = mrn
    body.update(overrides)
    return body


def _observation(mrn: str, **overrides) -> dict:
    body = {
        "resourceType": "Observation",
        "status": "final",
        "subject": {"reference": f"Patient/{mrn}"},
        "code": {"coding": [{"code": "8867-4", "display": "Heart rate", "system": "http://loinc.org"}]},
        "effectiveDateTime": "2026-05-01T10:00:00.000Z",
        "valueQuantity": {"value": 72, "unit": "beats/min"},
    }
    body.update(overrides)
    return body


def _appointment(mrn: str, practitioner: str, start: str, end: str, **overrides) -> dict:
    body = {
        "resourceType": "Appointment",
        "status": "booked",
        "start": start,
        "end": end,
        "participant": [
            {"actor": {"reference": f"Patient/{mrn}"}, "status": "accepted"},
            {"actor": {"reference": practitioner}, "status": "accepted"},
        ],
    }
    body.update(overrides)
    return body


def _new_patient(client, headers=ADMIN) -> str:
    resp = client.post("/healthcare/patients", json=_patient(f"MRN-TB-{_tag()}"), headers=headers)
    assert resp.status_code == 201, resp.text
    return resp.json()["id"]


# ---------------------------------------------------------------------------
# P1-2 typed bodies
# ---------------------------------------------------------------------------

POST_ROUTES = [
    ("/healthcare/patients", "HealthcarePatientInput", "HealthcarePatientRecord"),
    ("/healthcare/observations", "HealthcareObservationInput", "HealthcareObservationRecord"),
    ("/healthcare/appointments", "HealthcareAppointmentInput", "HealthcareAppointmentRecord"),
]


@pytest.mark.parametrize("path,body_schema,_response", POST_ROUTES)
def test_post_bodies_are_typed_fhir_schemas(path, body_schema, _response):
    spec = app.openapi()
    body = spec["paths"][path]["post"]["requestBody"]["content"]["application/json"]["schema"]
    assert body == {"$ref": f"#/components/schemas/{body_schema}"}
    component = spec["components"]["schemas"][body_schema]
    assert component["properties"], component
    # Extra FHIR elements are still accepted, and no field became required.
    assert component.get("additionalProperties") is True
    assert not component.get("required")


def test_frontend_payloads_are_accepted(client):
    created = client.post("/healthcare/patients", json=_patient(), headers=PASSENGER)
    assert created.status_code == 201, created.text
    mrn = created.json()["id"]
    obs = client.post("/healthcare/observations", json=_observation(mrn), headers=PASSENGER)
    assert obs.status_code == 201, obs.text
    appt = client.post(
        "/healthcare/appointments",
        json=_appointment(mrn, f"Practitioner/DR-TB-{_tag()}", "2027-03-01T09:00:00Z", "2027-03-01T09:45:00Z"),
        headers=PASSENGER,
    )
    assert appt.status_code == 201, appt.text


@pytest.mark.parametrize(
    "path,body,loc",
    [
        ("/healthcare/patients", _patient(name=5), ["body", "name"]),
        ("/healthcare/patients", _patient(telecom={"system": "phone"}), ["body", "telecom"]),
        ("/healthcare/observations", _observation("MRN-X", valueQuantity={"value": "lots"}), None),
        ("/healthcare/appointments", {"start": 20270301, "end": "2027-03-01T10:00:00Z"}, ["body", "start"]),
    ],
)
def test_wrong_json_types_are_refused_with_the_field_location(client, path, body, loc):
    resp = client.post(path, json=body, headers=ADMIN)
    assert resp.status_code == 422, resp.text
    if loc:
        assert resp.json()["detail"][0]["loc"][: len(loc)] == loc


@pytest.mark.parametrize(
    "path,message",
    [
        ("/healthcare/patients", "Patient Contract Validation Failure"),
        ("/healthcare/observations", "Observation Contract Validation Failure"),
        ("/healthcare/appointments", "Appointment Contract Validation Failure"),
    ],
)
def test_empty_body_still_gets_the_fhir_message(client, path, message):
    resp = client.post(path, json={}, headers=ADMIN)
    assert resp.status_code == 422
    assert message in resp.json()["detail"][0]["msg"]


# ---------------------------------------------------------------------------
# P1-3 IDs from the database, not len(store) + 1
# ---------------------------------------------------------------------------


@pytest.fixture
def old_counter_rows():
    """Rows at the IDs the old counter gave out first, owned by someone else."""
    other_owner = 990_000 + secrets.randbelow(9_000)
    ensure_user_row(other_owner)  # owner_user_id is a foreign key to users.id
    with SessionLocal() as db:
        db.execute(delete(HealthcareAppointmentModel).where(HealthcareAppointmentModel.id == OLD_FIRST_APPOINTMENT_ID))
        db.execute(delete(HealthcareObservationModel).where(HealthcareObservationModel.id == OLD_FIRST_OBSERVATION_ID))
        patient = db.get(HealthcarePatientModel, OLD_FIRST_PATIENT_ID)
        if patient is None:
            patient = HealthcarePatientModel(id=OLD_FIRST_PATIENT_ID)
            db.add(patient)
        patient.owner_user_id = other_owner
        patient.family_name = "Original"
        patient.given_names = ["Owner"]
        patient.gender = "male"
        patient.birth_date = "1970-01-01"
        patient.active = True
        db.flush()
        db.add(
            HealthcareObservationModel(
                id=OLD_FIRST_OBSERVATION_ID,
                patient_id=OLD_FIRST_PATIENT_ID,
                loinc_code="8867-4",
                display_name="Heart rate",
                value_quantity=60,
                unit="beats/min",
                status="final",
                effective_date_time="2020-01-01T00:00:00Z",
            )
        )
        db.add(
            HealthcareAppointmentModel(
                id=OLD_FIRST_APPOINTMENT_ID,
                patient_id=OLD_FIRST_PATIENT_ID,
                practitioner_ref=f"Practitioner/DR-OLD-{_tag()}",
                start_time="2020-01-01T09:00:00Z",
                end_time="2020-01-01T09:30:00Z",
                status="cancelled",
            )
        )
        db.commit()
    yield other_owner


def test_cold_start_patient_does_not_overwrite_another_users_row(client, old_counter_rows):
    healthcare_router.reset_healthcare_store()  # a fresh instance: empty in-memory store
    resp = client.post("/healthcare/patients", json=_patient(), headers=ADMIN)
    assert resp.status_code == 201, resp.text
    assert resp.json()["id"] != OLD_FIRST_PATIENT_ID
    with SessionLocal() as db:
        row = db.get(HealthcarePatientModel, OLD_FIRST_PATIENT_ID)
        assert (row.owner_user_id, row.family_name) == (old_counter_rows, "Original")


def test_cold_start_observation_and_appointment_ids_do_not_collide(client, old_counter_rows):
    mrn = _new_patient(client)
    healthcare_router.reset_healthcare_store()
    obs = client.post("/healthcare/observations", json=_observation(mrn), headers=ADMIN)
    assert obs.status_code == 201, obs.text
    assert obs.json()["id"] != OLD_FIRST_OBSERVATION_ID
    appt = client.post(
        "/healthcare/appointments",
        json=_appointment(mrn, f"Practitioner/DR-TB-{_tag()}", "2027-04-01T09:00:00Z", "2027-04-01T09:30:00Z"),
        headers=ADMIN,
    )
    assert appt.status_code == 201, appt.text
    assert appt.json()["id"] != OLD_FIRST_APPOINTMENT_ID


def test_generated_ids_are_random_and_keep_their_prefixes(client):
    first = client.post("/healthcare/patients", json=_patient(), headers=PASSENGER).json()["id"]
    healthcare_router.reset_healthcare_store()
    second = client.post("/healthcare/patients", json=_patient(), headers=PASSENGER).json()["id"]
    assert first != second
    assert re.fullmatch(r"MRN-HC-[0-9A-F]{12}", first) and re.fullmatch(r"MRN-HC-[0-9A-F]{12}", second)
    obs = client.post("/healthcare/observations", json=_observation(first), headers=PASSENGER).json()["id"]
    assert re.fullmatch(r"OBS-[0-9A-F]{12}", obs)
    appt = client.post(
        "/healthcare/appointments",
        json=_appointment(first, f"Practitioner/DR-TB-{_tag()}", "2027-05-01T09:00:00Z", "2027-05-01T09:30:00Z"),
        headers=PASSENGER,
    ).json()["id"]
    assert re.fullmatch(r"APPT-HC-[0-9A-F]{12}", appt)


def test_generated_id_skips_an_id_the_database_already_has(monkeypatch):
    taken = f"MRN-HC-{_tag()}TAKEN"
    candidates = iter([taken, "MRN-HC-FRESH"])
    monkeypatch.setattr(healthcare_router, "_random_id", lambda prefix: next(candidates))
    with SessionLocal() as db:
        db.add(
            HealthcarePatientModel(
                id=taken, family_name="Taken", given_names=["Row"], gender="other", birth_date="1980-01-01"
            )
        )
        db.commit()
        assert healthcare_router._new_id(db, HealthcarePatientModel, "MRN-HC-") == "MRN-HC-FRESH"


# ---------------------------------------------------------------------------
# P2-1 one header, one defect
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("key", sorted(HEALTHCARE_DEFECT_REGISTRY))
def test_resolve_defect_accepts_registry_keys_and_their_codes(key):
    expected = HealthcareDefectType(key)
    assert healthcare_router.resolve_defect(key) is expected
    assert healthcare_router.resolve_defect(HEALTHCARE_DEFECT_REGISTRY[key].code) is expected


@pytest.mark.parametrize(
    "value", [None, "", "DEF-HC-007", "def-hc-001", "DEF-FT-001", "DEF-EC-004", "HC-DEF-001", "SCHEMA_DRIFT"]
)
def test_resolve_defect_rejects_values_outside_the_registry(value):
    assert healthcare_router.resolve_defect(value) is None


def test_every_registry_code_is_unique():
    codes = [definition.code for definition in HEALTHCARE_DEFECT_REGISTRY.values()]
    assert len(codes) == len(set(codes))


def test_rag_defect_code_does_not_bypass_patient_schema_validation(client):
    invalid = _patient(f"MRN-TB-{_tag()}", name=[])
    resp = client.post("/healthcare/patients", json=invalid, headers={**ADMIN, "X-Simulate-Defect": "DEF-HC-005"})
    assert resp.status_code == 422


def test_schema_defect_code_bypasses_patient_schema_validation(client):
    invalid = _patient(f"MRN-TB-{_tag()}", name=[])
    resp = client.post("/healthcare/patients", json=invalid, headers={**ADMIN, "X-Simulate-Defect": "DEF-HC-002"})
    assert resp.status_code == 201, resp.text


def test_dosage_defect_code_does_not_allow_double_booking(client):
    mrn = _new_patient(client)
    practitioner = f"Practitioner/DR-TB-{_tag()}"
    first = _appointment(mrn, practitioner, "2027-06-01T09:00:00Z", "2027-06-01T09:30:00Z")
    assert client.post("/healthcare/appointments", json=first, headers=ADMIN).status_code == 201
    clash = _appointment(mrn, practitioner, "2027-06-01T09:15:00Z", "2027-06-01T09:45:00Z")
    resp = client.post("/healthcare/appointments", json=clash, headers={**ADMIN, "X-Simulate-Defect": "DEF-HC-004"})
    assert resp.status_code == 409
    resp = client.post("/healthcare/appointments", json=clash, headers={**ADMIN, "X-Simulate-Defect": "DEF-HC-003"})
    assert resp.status_code == 201


DOSAGE = {
    "patient_id": "MRN-DOSE",
    "drug_name": "Amoxicillin",
    "patient_weight_kg": 15.5,
    "recommended_mg_per_kg": 13,
    "frequency_hours": 8,
}


def test_double_booking_code_does_not_round_the_dosage(client):
    resp = client.post("/healthcare/dosage/calculate", json=DOSAGE, headers={"X-Simulate-Defect": "DEF-HC-003"})
    assert resp.status_code == 200
    assert resp.json()["single_dose_mg"] == 201.5 and resp.json()["precision_verified"] is True


def test_rounding_code_rounds_the_dosage(client):
    resp = client.post("/healthcare/dosage/calculate", json=DOSAGE, headers={"X-Simulate-Defect": "DEF-HC-004"})
    assert resp.status_code == 200
    assert resp.json()["single_dose_mg"] == 200.0 and resp.json()["precision_verified"] is False


def test_idor_code_fires_the_idor_defect(client):
    mrn = _new_patient(client)
    path = f"/healthcare/patients/{mrn}"
    denied = {**PASSENGER, "X-User-Role": "unauthorized"}
    assert client.get(path, headers=denied).status_code == 403
    resp = client.get(path, headers={**denied, "X-Simulate-Defect": "DEF-HC-006"})
    assert resp.status_code == 200


# ---------------------------------------------------------------------------
# P2-9 input caps
# ---------------------------------------------------------------------------

LONG = "x" * 300


@pytest.mark.parametrize(
    "path,body",
    [
        ("/healthcare/patients", _patient(id="M" * 65)),
        ("/healthcare/patients", _patient(name=[{"family": "x" * 101, "given": ["A"]}])),
        ("/healthcare/patients", _patient(name=[{"family": "F", "given": ["g"] * 11}])),
        ("/healthcare/patients", _patient(telecom=[{"system": "phone", "value": "1"}] * 21)),
        ("/healthcare/patients", _patient(ssn_raw="1" * 33)),
        ("/healthcare/patients", _patient(**{f"ext{i}": i for i in range(33)})),
        ("/healthcare/patients", _patient(note="n" * 40_000)),
        ("/healthcare/observations", _observation("MRN-X", effectiveDateTime="2026" + "0" * 60)),
        ("/healthcare/observations", _observation("MRN-X", code={"coding": [{"code": LONG}]})),
        (
            "/healthcare/appointments",
            _appointment("MRN-X", "Practitioner/" + LONG, "2027-01-01T09:00:00Z", "2027-01-01T09:30:00Z"),
        ),
    ],
)
def test_oversized_inputs_are_refused(client, path, body):
    resp = client.post(path, json=body, headers=ADMIN)
    assert resp.status_code == 422, resp.text


def test_oversized_dosage_identifiers_are_refused(client):
    for key, size in (("patient_id", 65), ("drug_name", 201)):
        resp = client.post("/healthcare/dosage/calculate", json={**DOSAGE, key: "x" * size})
        assert resp.status_code == 422, key
        assert resp.json()["detail"][0]["loc"] == ["body", key]


def test_oversized_observation_filter_is_refused(client):
    resp = client.get("/healthcare/observations", params={"patient_id": "x" * 129}, headers=ADMIN)
    assert resp.status_code == 422
    assert resp.json()["detail"][0]["loc"] == ["query", "patient_id"]


def test_caps_are_documented_on_the_schemas():
    patient = healthcare_schemas.HealthcarePatientInput.model_json_schema()
    assert patient["properties"]["id"]["anyOf"][0]["maxLength"] == 64


# ---------------------------------------------------------------------------
# P2-11 response models
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("path,_body,record", POST_ROUTES)
def test_post_responses_reference_their_record_model(path, _body, record):
    spec = app.openapi()
    schema = spec["paths"][path]["post"]["responses"]["201"]["content"]["application/json"]["schema"]
    assert schema == {"$ref": f"#/components/schemas/{record}"}
    assert spec["components"]["schemas"][record].get("additionalProperties") is True


def test_patient_echo_keeps_extra_keys_and_adds_no_nulls(client):
    body = _patient(f"MRN-TB-{_tag()}", meta={"source": "typed-test"}, address=[{"city": "Springfield"}])
    resp = client.post("/healthcare/patients", json=body, headers=ADMIN)
    assert resp.status_code == 201
    data = resp.json()
    assert set(data) == (set(body) - {"ssn_raw"}) | {"ssn_masked", "phone_masked"}
    assert data["meta"] == {"source": "typed-test"} and data["address"] == [{"city": "Springfield"}]
    assert data["ssn_masked"] == "***-**-6789" and data["phone_masked"] == "***-***-4242"
    assert data["telecom"][0]["value"] == "***-***-4242"


def test_observation_and_appointment_echo_the_request(client):
    mrn = _new_patient(client)
    obs_body = _observation(mrn, id=f"OBS-TB-{_tag()}", note=[{"text": "resting"}])
    obs = client.post("/healthcare/observations", json=obs_body, headers=ADMIN)
    assert obs.status_code == 201
    expected = json.loads(json.dumps(obs_body))
    expected["valueQuantity"]["code"] = "beats/min"  # the handler fills an empty UCUM code from the unit
    assert obs.json() == expected
    assert isinstance(obs.json()["valueQuantity"]["value"], int)  # 72 stays 72, not 72.0

    appt_body = _appointment(
        mrn,
        f"Practitioner/DR-TB-{_tag()}",
        "2027-07-01T09:00:00+02:00",
        "2027-07-01T09:30:00+02:00",
        id=f"APPT-TB-{_tag()}",
        description="Check-up",
    )
    appt = client.post("/healthcare/appointments", json=appt_body, headers=ADMIN)
    assert appt.status_code == 201
    assert appt.json() == appt_body
