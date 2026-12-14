"""Healthcare, Telecom and E-commerce endpoints under a database outage (gap review S11).

The outage is injected at the DBAPI cursor (see ``fault_injection.py``).
Today these routers catch every database error and answer from their
in-memory stores, so an outage is invisible to the client. Each test below
asserts that behaviour and is a known gap: a fix (fail closed with a 503)
must flip it.

- KG-RES-03 ``test_known_gap_patient_write_reports_201_when_database_fails``:
  POST /healthcare/patients answers 201 although nothing was stored.
- KG-RES-04 ``test_known_gap_patient_list_outage_serves_unscoped_memory``:
  GET /healthcare/patients answers 200 from the in-memory store during an
  outage, without owner scoping: a passenger sees another user's patient.
- KG-RES-05 ``test_known_gap_subscriber_write_reports_201_when_database_fails``:
  POST /telecom/subscribers answers 201 although nothing was stored.
- KG-RES-06 ``test_known_gap_product_catalog_outage_serves_memory_as_200``:
  GET /ecommerce/products answers 200 from the in-memory catalog.

The pending ownership/fail-closed router PRs change this behaviour; flip
these tests in the PR that merges second.
"""
from __future__ import annotations

import random
import uuid
from contextlib import contextmanager

import pytest
from fastapi.testclient import TestClient

from app.db.database import get_db
from app.main import app
from app.models.healthcare import HealthcarePatientModel
from app.models.telecom import TelecomSubscriberModel
from domains.telecom.factories import SubscriberFactory
from tests.conftest import auth_headers

from resilience.fault_injection import database_fault


@pytest.fixture()
def api():
    with TestClient(app, raise_server_exceptions=False) as test_client:
        yield test_client


@contextmanager
def app_session():
    provider = app.dependency_overrides.get(get_db, get_db)
    generator = provider()
    session = next(generator)
    try:
        yield session
    finally:
        generator.close()


def _patient(patient_id: str, family: str) -> dict:
    return {
        "resourceType": "Patient",
        "id": patient_id,
        "active": True,
        "name": [{"family": family, "given": ["Resilience"]}],
        "gender": "female",
        "birthDate": "1990-02-03",
        "telecom": [{"system": "phone", "value": "555-0142"}],
        "ssn_raw": "123-45-6789",
    }


def _patient_id() -> str:
    return f"MRN-RES-{uuid.uuid4().hex[:10].upper()}"


def test_known_gap_patient_write_reports_201_when_database_fails(api):
    patient_id = _patient_id()

    with database_fault(fail=True) as fault:
        response = api.post(
            "/healthcare/patients", json=_patient(patient_id, "Outage"), headers=auth_headers()
        )

    assert fault.faulted >= 1
    assert response.status_code == 201
    assert response.json()["id"] == patient_id
    with app_session() as db:
        assert db.get(HealthcarePatientModel, patient_id) is None


def test_known_gap_patient_list_outage_serves_unscoped_memory(api):
    own_id, other_id = _patient_id(), _patient_id()
    passenger = auth_headers("passenger@qahub.io")
    created_own = api.post("/healthcare/patients", json=_patient(own_id, "Own"), headers=passenger)
    created_other = api.post(
        "/healthcare/patients", json=_patient(other_id, "Other"), headers=auth_headers("qa@qahub.io")
    )
    assert (created_own.status_code, created_other.status_code) == (201, 201)

    healthy = api.get("/healthcare/patients", headers=passenger)
    assert healthy.status_code == 200
    healthy_ids = {p["id"] for p in healthy.json()}
    assert own_id in healthy_ids
    assert other_id not in healthy_ids  # owner scoping works while the database is up

    with database_fault(fail=True) as fault:
        outage = api.get("/healthcare/patients", headers=passenger)

    assert fault.faulted >= 1
    assert outage.status_code == 200
    outage_ids = {p["id"] for p in outage.json()}
    assert other_id in outage_ids  # another user's patient, served from memory


def test_known_gap_subscriber_write_reports_201_when_database_fails(api):
    subscriber = SubscriberFactory.build(index=random.randint(7000, 9999))
    payload = subscriber.model_dump(mode="json")

    with database_fault(fail=True) as fault:
        response = api.post("/telecom/subscribers", json=payload, headers=auth_headers())

    assert fault.faulted >= 1
    assert response.status_code == 201
    assert response.json()["msisdn"] == subscriber.msisdn
    with app_session() as db:
        stored = (
            db.query(TelecomSubscriberModel)
            .filter(TelecomSubscriberModel.msisdn == subscriber.msisdn)
            .first()
        )
    assert stored is None


def test_known_gap_product_catalog_outage_serves_memory_as_200(api):
    healthy = api.get("/ecommerce/products")
    assert healthy.status_code == 200

    with database_fault(fail=True) as fault:
        outage = api.get("/ecommerce/products")

    assert fault.faulted >= 1
    assert outage.status_code == 200
    assert {p["sku"] for p in outage.json()} == {p["sku"] for p in healthy.json()}
