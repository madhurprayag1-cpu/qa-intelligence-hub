"""Typed response contract for the airline, auth, defect, search, health,
healthcare and payment routers (roadmap P2-11, safe part).

Each route below declares a Pydantic ``response_model`` so the OpenAPI
breaking-change gate (qa-engine/openapi_diff.py) can see its response shape.
Typing must not change what clients receive, so besides checking the OpenAPI
``$ref``, the tests call each handler directly and require the HTTP response
bytes to equal what FastAPI sent before the route was typed
(``jsonable_encoder`` + ``JSONResponse``): no key dropped, renamed, reordered
or added by the model.
"""

import asyncio
import json
import secrets
from datetime import datetime
from types import SimpleNamespace
from typing import List

import pytest
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from pydantic import TypeAdapter, ValidationError
from sqlalchemy import select
from sqlalchemy.orm import aliased

from app.core.auth import User
from app.core.errors import INTERNAL_ERROR_CODE, INTERNAL_ERROR_MESSAGE, error_body
from app.core.timeutil import as_naive_utc
from app.main import app
from app.models.airport import Airport
from app.models.flight import Flight
from app.models.healthcare import (
    HealthcareAppointmentModel,
    HealthcareObservationModel,
    HealthcarePatientModel,
)
from app.routers import airlines, airports, auth, flight_search, health, healthcare
from app.schemas.common import ErrorDetail, ErrorEnvelope, Page
from app.schemas.healthcare import HealthcarePatientSummary
from tests.conftest import auth_headers_for_user

# (method, path, success status, component the success response references, is a list)
TYPED_ROUTES = [
    ("get", "/airlines", "200", "AirlineSummary", True),
    ("get", "/airports", "200", "AirportSummary", True),
    ("post", "/auth/login", "200", "TokenResponse", False),
    ("get", "/auth/demo-users", "200", "DemoUser", True),
    ("post", "/auth/demo-session", "200", "TokenResponse", False),
    ("get", "/auth/me", "200", "User", False),
    ("get", "/defects", "200", "DefectSummary", True),
    ("get", "/defects/{defect_id}", "200", "DefectSummary", False),
    ("get", "/search/flights", "200", "FlightSearchResult", True),
    ("get", "/health", "200", "LivenessResponse", False),
    ("get", "/health/ready", "200", "ReadinessResponse", False),
    ("get", "/healthcare/patients", "200", "HealthcarePatientSummary", True),
    ("get", "/healthcare/patients/{patient_id}", "200", "HealthcarePatient", False),
    ("delete", "/healthcare/patients/{patient_id}/personal-data", "200", "HealthcarePatientErasure", False),
    ("get", "/healthcare/practitioners", "200", "HealthcarePractitioner", True),
    ("get", "/healthcare/observations", "200", "HealthcareObservation", True),
    ("get", "/healthcare/appointments", "200", "HealthcareAppointment", True),
    ("post", "/healthcare/patients", "201", "HealthcarePatientRecord", False),
    ("post", "/healthcare/observations", "201", "HealthcareObservationRecord", False),
    ("post", "/healthcare/appointments", "201", "HealthcareAppointmentRecord", False),
    ("post", "/healthcare/dosage/calculate", "200", "PediatricDosageResponse", False),
    ("get", "/healthcare/defects", "200", "DefectSummary", True),
    ("post", "/payments", "201", "PaymentResponse", False),
    ("get", "/payments/{booking_id}", "200", "PaymentResponse", False),
]

# Routes of these routers that stay untyped, with the reason. None are left:
# the healthcare POST routes now declare open record models (roadmap P2-11)
# that keep the extra FHIR keys clients send.
KNOWN_UNTYPED: dict = {}

ROUTER_PREFIXES = ("/airlines", "/airports", "/auth/", "/defects", "/search/", "/health", "/payments")


def _openapi():
    return app.openapi()


def _success_schema(spec, method, path, status):
    return spec["paths"][path][method]["responses"][status]["content"]["application/json"]["schema"]


def _as_naive_columns(value):
    """``value`` with every datetime as naive UTC: what the columns returned before they became
    timestamptz (P2-7). The untyped route sent naive text; the API still does."""
    if isinstance(value, datetime):
        return as_naive_utc(value)
    if isinstance(value, dict):
        return {key: _as_naive_columns(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_as_naive_columns(item) for item in value]
    return value


def _legacy_body(raw) -> bytes:
    """The bytes FastAPI sent for ``raw`` while the route had no response_model."""
    return JSONResponse(jsonable_encoder(_as_naive_columns(raw))).body


def _fake_request():
    return SimpleNamespace(headers={}, query_params={}, state=SimpleNamespace(), url=SimpleNamespace(path="/"))


@pytest.mark.parametrize("method,path,status,component,is_list", TYPED_ROUTES)
def test_typed_route_success_response_references_its_model(method, path, status, component, is_list):
    schema = _success_schema(_openapi(), method, path, status)
    if is_list:
        assert schema["type"] == "array", schema
    ref_holder = schema["items"] if is_list else schema
    assert ref_holder.get("$ref") == f"#/components/schemas/{component}", schema


def test_every_route_of_these_routers_is_typed_or_a_listed_exception():
    spec = _openapi()
    typed = {(m, p) for m, p, *_ in TYPED_ROUTES}
    seen = set()
    for path, item in spec["paths"].items():
        if not path.startswith(ROUTER_PREFIXES):
            continue
        for method in item:
            seen.add((method, path))
    assert seen == typed | set(KNOWN_UNTYPED), sorted(seen ^ (typed | set(KNOWN_UNTYPED)))
    for (method, path), reason in KNOWN_UNTYPED.items():
        schema = _success_schema(spec, method, path, "201")
        assert schema.get("type") == "object" and schema.get("additionalProperties") is True, reason


def test_documented_not_found_responses_use_error_detail():
    spec = _openapi()
    for path in ("/defects/{defect_id}", "/healthcare/patients/{patient_id}", "/payments/{booking_id}"):
        schema = spec["paths"][path]["get"]["responses"]["404"]["content"]["application/json"]["schema"]
        assert schema == {"$ref": "#/components/schemas/ErrorDetail"}


# ---------------------------------------------------------------------------
# Real responses: same bytes as the untyped route sent, and valid for the model
# ---------------------------------------------------------------------------


def test_airlines_and_airports_bytes_unchanged(client, db_session):
    for path, handler in (("/airlines", airlines.list_airlines), ("/airports", airports.list_airports)):
        response = client.get(path)
        assert response.status_code == 200
        assert response.json(), f"{path} returned no rows to compare"
        assert response.content == _legacy_body(handler(db_session))


def test_demo_users_and_liveness_bytes_unchanged(client):
    response = client.get("/auth/demo-users")
    assert response.status_code == 200
    assert response.content == _legacy_body(asyncio.run(auth.list_demo_users()))
    assert all(set(user) == {"role", "name", "email"} for user in response.json())

    response = client.get("/health")
    assert response.status_code == 200
    assert response.content == _legacy_body(asyncio.run(health.health_check()))


@pytest.mark.parametrize("defect_header", [None, "STALE_INVENTORY"])
def test_flight_search_bytes_unchanged(client, db_session, defect_header):
    origin_airport, destination_airport = aliased(Airport), aliased(Airport)
    origin, destination = db_session.execute(
        select(origin_airport.code, destination_airport.code)
        .select_from(Flight)
        .join(origin_airport, Flight.origin_id == origin_airport.id)
        .join(destination_airport, Flight.destination_id == destination_airport.id)
        .where(Flight.active.is_(True))
        .order_by(Flight.id)
        .limit(1)
    ).one()
    headers = {"X-Simulate-Defect": defect_header} if defect_header else {}
    response = client.get("/search/flights", params={"origin": origin, "destination": destination}, headers=headers)
    assert response.status_code == 200
    assert response.json(), "search returned no flights to compare"
    request = _fake_request()
    request.headers = {"x-simulate-defect": defect_header} if defect_header else {}
    raw = flight_search.search_flights(request, origin, destination, None, db_session)
    assert response.content == _legacy_body(raw)


def _patient_body(mrn, phone=True):
    telecom = [{"system": "email", "value": f"{mrn.lower()}@example.test"}]
    if phone:
        telecom.append({"system": "phone", "value": "+1 555 010 4242"})
    return {
        "resourceType": "Patient",
        "id": mrn,
        "active": True,
        "name": [{"family": "Contract", "given": ["Typed"]}],
        "gender": "female",
        "birthDate": "1984-02-29",
        "telecom": telecom,
        "ssn_raw": "123-45-6789",
    }


@pytest.fixture
def healthcare_records(client):
    """One owner with two patients (one without phone), an observation and an appointment."""
    healthcare.reset_healthcare_store()
    suffix = secrets.token_hex(4).upper()
    owner = User(
        id=96000 + secrets.randbelow(900),
        email=f"typed-{suffix.lower()}@example.test",
        name="Typed Owner",
        role="passenger",
    )
    headers = auth_headers_for_user(owner)
    mrn, bare_mrn = f"MRN-TYPED-{suffix}", f"MRN-TYPED-{suffix}-B"
    assert client.post("/healthcare/patients", json=_patient_body(mrn), headers=headers).status_code == 201
    assert (
        client.post("/healthcare/patients", json=_patient_body(bare_mrn, phone=False), headers=headers).status_code
        == 201
    )
    observation = {
        "resourceType": "Observation",
        "id": f"OBS-TYPED-{suffix}",
        "status": "final",
        "code": {"coding": [{"system": "http://loinc.org", "code": "8867-4", "display": "Heart rate"}]},
        "subject": {"reference": f"Patient/{mrn}"},
        "effectiveDateTime": "2026-01-02T10:00:00+02:00",
        "valueQuantity": {"value": 72.5, "unit": "beats/minute"},
    }
    assert client.post("/healthcare/observations", json=observation, headers=headers).status_code == 201
    appointment = {
        "resourceType": "Appointment",
        "id": f"APPT-TYPED-{suffix}",
        "status": "booked",
        "start": "2026-03-01T09:00:00+01:00",
        "end": "2026-03-01T09:30:00+01:00",
        "participant": [
            {"actor": {"reference": f"Patient/{mrn}"}, "status": "accepted"},
            {"actor": {"reference": f"Practitioner/DR-TYPED-{suffix}"}, "status": "accepted"},
        ],
    }
    assert client.post("/healthcare/appointments", json=appointment, headers=headers).status_code == 201
    yield SimpleNamespace(owner=owner, headers=headers, mrn=mrn, bare_mrn=bare_mrn)
    healthcare.reset_healthcare_store()


def test_healthcare_patient_reads_bytes_unchanged(client, db_session, healthcare_records):
    rec = healthcare_records
    request = _fake_request()

    owner_list = client.get("/healthcare/patients", headers=rec.headers)
    assert owner_list.status_code == 200
    rows = owner_list.json()
    assert {row["id"] for row in rows} == {rec.mrn, rec.bare_mrn}
    # The owner sees the owner-only keys, and a patient without phone keeps "phone": null.
    assert [row["phone"] for row in rows if row["id"] == rec.bare_mrn] == [None]
    raw = healthcare.list_patients(request, 50, 0, rec.owner, db_session)
    assert owner_list.content == _legacy_body(raw)

    # A clinician sees every patient without the owner-only keys: absent, not null.
    clinician = User(id=96999, email="typed-clinician@example.test", name="Clinician", role="practitioner")
    clinician_headers = auth_headers_for_user(clinician)
    clinician_list = client.get("/healthcare/patients", params={"limit": 200}, headers=clinician_headers)
    assert clinician_list.status_code == 200
    ours = [row for row in clinician_list.json() if row["id"] == rec.mrn]
    assert ours and set(ours[0]) == {"id", "mrn", "first_name", "last_name", "gender", "status"}
    raw = healthcare.list_patients(request, 200, 0, clinician, db_session)
    assert clinician_list.content == _legacy_body(raw)
    TypeAdapter(List[HealthcarePatientSummary]).validate_python(clinician_list.json())

    for mrn in (rec.mrn, rec.bare_mrn):
        response = client.get(f"/healthcare/patients/{mrn}", headers=rec.headers)
        assert response.status_code == 200
        assert response.content == _legacy_body(
            healthcare._patient_resource(db_session.get(HealthcarePatientModel, mrn))
        )


def test_healthcare_observation_and_appointment_lists_bytes_unchanged(client, db_session, healthcare_records):
    rec = healthcare_records
    observations = client.get("/healthcare/observations", params={"patient_id": rec.mrn}, headers=rec.headers)
    assert observations.status_code == 200 and len(observations.json()) == 1
    rows = db_session.query(HealthcareObservationModel).filter_by(patient_id=rec.mrn).all()
    assert observations.content == _legacy_body([healthcare._observation_resource(o) for o in rows])

    appointments = client.get("/healthcare/appointments", headers=rec.headers)
    assert appointments.status_code == 200 and len(appointments.json()) == 1
    rows = db_session.query(HealthcareAppointmentModel).filter_by(patient_id=rec.mrn).all()
    assert appointments.content == _legacy_body([healthcare._appointment_resource(a) for a in rows])


def test_healthcare_static_lists_and_erasure_bytes_unchanged(client, healthcare_records):
    rec = healthcare_records
    response = client.get("/healthcare/practitioners")
    assert response.content == _legacy_body(healthcare.SYNTHETIC_PRACTITIONERS)
    response = client.get("/healthcare/defects")
    assert response.content == _legacy_body(asyncio.run(healthcare.list_healthcare_defects()))

    erased = client.delete(f"/healthcare/patients/{rec.bare_mrn}/personal-data", headers=rec.headers)
    assert erased.status_code == 200
    body = erased.json()
    assert list(body) == ["id", "erased_fields", "erased_at"]
    assert body["id"] == rec.bare_mrn and body["erased_at"].endswith("Z")
    expected = {
        "id": rec.bare_mrn,
        "erased_fields": ["name", "birthDate", "gender", "email", "phone", "ssn"],
        "erased_at": body["erased_at"],
    }
    assert erased.content == _legacy_body(expected)


# ---------------------------------------------------------------------------
# Shared models: error shapes and Page[T]
# ---------------------------------------------------------------------------


def test_http_exception_body_matches_error_detail(client):
    response = client.get("/defects/NO-SUCH-DEFECT")
    assert response.status_code == 404
    assert set(response.json()) == {"detail"}
    ErrorDetail.model_validate(response.json())


def test_server_fault_body_matches_error_envelope():
    body = error_body(INTERNAL_ERROR_MESSAGE, INTERNAL_ERROR_CODE, "req_123")
    envelope = ErrorEnvelope.model_validate(body)
    assert envelope.model_dump() == body
    assert ErrorEnvelope.model_validate(error_body("x", "CONFLICT", None)).request_id is None
    assert list(ErrorEnvelope.model_fields) == list(body)


def test_page_model_is_generic_and_validates_bounds():
    page = Page[int](items=[1, 2], total=5, limit=2, offset=0)
    assert page.model_dump() == {"items": [1, 2], "total": 5, "limit": 2, "offset": 0}
    schema = Page[ErrorDetail].model_json_schema()
    assert schema["properties"]["items"]["items"] == {"$ref": "#/$defs/ErrorDetail"}
    for bad in ({"total": -1}, {"limit": 0}, {"offset": -1}, {"items": ["x"]}):
        with pytest.raises(ValidationError):
            Page[int].model_validate({"items": [1], "total": 1, "limit": 1, "offset": 0, **bad})


def test_error_models_serialise_as_plain_json():
    assert json.loads(ErrorDetail(detail="Not found").model_dump_json()) == {"detail": "Not found"}
