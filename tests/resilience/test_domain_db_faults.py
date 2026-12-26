"""Healthcare, Telecom and E-commerce endpoints under a database outage (gap review S11).

The outage is injected at the DBAPI cursor (see ``fault_injection.py``).
These routers used to catch every database error and answer from their
in-memory stores, so an outage was invisible to the client (known gaps
KG-RES-03 to KG-RES-06). The ownership and fail-closed router fixes
(roadmap P1-1, P1-3) closed them; each test now asserts the fixed
behaviour: the request fails with 503 and nothing is stored or leaked.

- KG-RES-03: POST /healthcare/patients during an outage returns 503 and stores nothing.
- KG-RES-04: GET /healthcare/patients during an outage returns 503, never
  another user's patient from memory.
- KG-RES-05: POST /telecom/subscribers during an outage returns 503 and stores nothing.
- KG-RES-06: GET /ecommerce/products during an outage returns 503, not a
  stale in-memory catalog.
"""

from __future__ import annotations

import secrets
import uuid

from sqlalchemy import or_

from app.core.auth import User
from app.models.healthcare import HealthcarePatientModel
from app.models.telecom import TelecomSubscriberModel
from domains.telecom.factories import SubscriberFactory
from tests.conftest import auth_headers, auth_headers_for_user

from resilience.fault_injection import app_session, database_fault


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


def test_patient_write_fails_closed_when_database_fails(api):
    patient_id = _patient_id()

    with database_fault(fail=True) as fault:
        response = api.post("/healthcare/patients", json=_patient(patient_id, "Outage"), headers=auth_headers())

    assert fault.faulted >= 1
    assert response.status_code == 503
    with app_session() as db:
        assert db.get(HealthcarePatientModel, patient_id) is None


def test_patient_list_outage_fails_closed_without_leaking_other_patients(api):
    own_id, other_id = _patient_id(), _patient_id()
    # A new user in each run: the demo passenger's patients of earlier runs fill the first page of the list.
    owner_id = 970_000_000 + secrets.randbelow(100_000_000)
    passenger = auth_headers_for_user(
        User(id=owner_id, email=f"res-{owner_id}@example.test", name="Resilience Owner", role="passenger")
    )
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
    assert outage.status_code == 503
    assert other_id not in outage.text  # never another user's patient from memory


def test_subscriber_write_fails_closed_when_database_fails(api):
    # Earlier tests may leave subscribers in the shared test database.
    # Pick the first unused synthetic identity rather than a random index.
    with app_session() as db:
        for index in range(7000, 10000):
            subscriber = SubscriberFactory.build(index=index)
            identity = or_(
                TelecomSubscriberModel.subscriber_id == subscriber.subscriber_id,
                TelecomSubscriberModel.msisdn == subscriber.msisdn,
                TelecomSubscriberModel.iccid == subscriber.sim.iccid,
                TelecomSubscriberModel.imsi == subscriber.sim.imsi,
            )
            if db.query(TelecomSubscriberModel).filter(identity).first() is None:
                break
        else:
            raise AssertionError("No unused synthetic telecom subscriber identity")
        assert db.query(TelecomSubscriberModel).filter(identity).first() is None

    payload = subscriber.model_dump(mode="json")

    with database_fault(fail=True) as fault:
        response = api.post("/telecom/subscribers", json=payload, headers=auth_headers())

    assert fault.faulted >= 1
    assert response.status_code == 503
    with app_session() as db:
        stored = db.query(TelecomSubscriberModel).filter(identity).first()
    assert stored is None


def test_product_catalog_outage_fails_closed(api):
    healthy = api.get("/ecommerce/products")
    assert healthy.status_code == 200

    with database_fault(fail=True) as fault:
        outage = api.get("/ecommerce/products")

    assert fault.faulted >= 1
    assert outage.status_code == 503
