"""Healthcare typed times and practitioner double-booking (roadmap P2-7, gap review S3).

Appointment and observation times are stored twice: the text the client sent
(returned unchanged, so the API's JSON stays the same) and a UTC timestamp used
for conflict checks and ordering. On PostgreSQL an exclusion constraint refuses
two overlapping active bookings of one practitioner, so two app instances that
both pass the router's read check cannot both book the slot.

The PostgreSQL-only tests are defined only when the app runs on PostgreSQL
(they are not skipped elsewhere: the release gate counts skips as failures).
"""

import secrets
import threading
import time
from datetime import datetime, timezone

import pytest
from sqlalchemy import select, text

from app.db.database import SessionLocal, engine
from app.models.healthcare import (
    HealthcareAppointmentModel,
    HealthcareObservationModel,
    HealthcarePatientModel,
)
from app.routers import healthcare as healthcare_router
from app.routers.healthcare import parse_utc_instant, reset_healthcare_store
from tests.conftest import auth_headers

ADMIN = auth_headers("admin@qahub.io")
ON_POSTGRES = engine.dialect.name == "postgresql"


@pytest.fixture(autouse=True)
def clean_store():
    reset_healthcare_store()
    yield
    reset_healthcare_store()


def _tag() -> str:
    return secrets.token_hex(4).upper()


def _appointment(practitioner: str, start: str, end: str, mrn: str | None = None) -> dict:
    tag = _tag()
    return {
        "resourceType": "Appointment",
        "id": f"APPT-TT-{tag}",
        "status": "booked",
        "start": start,
        "end": end,
        "participant": [
            {"actor": {"reference": f"Patient/{mrn or 'MRN-TT-' + tag}"}, "status": "accepted"},
            {"actor": {"reference": practitioner}, "status": "accepted"},
        ],
    }


def _as_utc(value: datetime) -> datetime:
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def _practitioner() -> str:
    return f"Practitioner/DR-TT-{_tag()}"


def _book(client, body: dict):
    return client.post("/healthcare/appointments", json=body, headers=ADMIN)


def _all_appointments(client) -> list:
    items, offset = [], 0
    while True:
        page = client.get("/healthcare/appointments", headers=ADMIN, params={"limit": 200, "offset": offset}).json()
        items.extend(page)
        if len(page) < 200:
            return items
        offset += 200


# --- parsing ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("2032-01-05T09:00:00Z", datetime(2032, 1, 5, 9, 0, tzinfo=timezone.utc)),
        ("2032-01-05T09:00:00", datetime(2032, 1, 5, 9, 0, tzinfo=timezone.utc)),
        ("2032-01-05T14:30:00+05:30", datetime(2032, 1, 5, 9, 0, tzinfo=timezone.utc)),
        ("2032-01-05T09:00:00.250Z", datetime(2032, 1, 5, 9, 0, 0, 250000, tzinfo=timezone.utc)),
        ("2032-01-05", datetime(2032, 1, 5, tzinfo=timezone.utc)),
        ("next tuesday", None),
        ("2032-13-45T00:00:00Z", None),
        ("", None),
        (None, None),
        (20320105, None),
    ],
)
def test_parse_utc_instant(value, expected):
    assert parse_utc_instant(value) == expected


# --- back-compat: the JSON keeps the exact strings the client sent -------------------------


@pytest.mark.parametrize(
    ("start", "end"),
    [
        ("2034-02-01T09:00:00Z", "2034-02-01T09:30:00Z"),
        ("2034-02-01T09:00:00", "2034-02-01T09:30:00"),  # AppointmentFactory's format
        ("2034-02-01T14:30:00+05:30", "2034-02-01T15:00:00+05:30"),
        ("2034-02-01T09:00:00.000Z", "2034-02-01T09:30:00.000Z"),  # browser toISOString()
    ],
)
def test_appointment_times_are_returned_exactly_as_sent(client, db_session, start, end):
    practitioner = _practitioner()
    body = _appointment(practitioner, start, end)

    created = _book(client, body)
    assert created.status_code == 201, created.text
    assert (created.json()["start"], created.json()["end"]) == (start, end)

    listed = [a for a in _all_appointments(client) if a["id"] == body["id"]]
    assert len(listed) == 1
    assert (listed[0]["start"], listed[0]["end"]) == (start, end)
    assert set(listed[0]) == {"resourceType", "id", "status", "start", "end", "participant"}

    row = db_session.get(HealthcareAppointmentModel, body["id"])
    assert (row.start_time, row.end_time) == (start, end)
    # SQLite returns naive UTC; PostgreSQL returns an aware value.
    assert _as_utc(row.start_at) == parse_utc_instant(start)
    assert _as_utc(row.end_at) == parse_utc_instant(end)


def test_observation_time_is_returned_exactly_as_sent_and_listed_in_time_order(client):
    mrn = f"MRN-TT-{_tag()}"
    sent = [
        ("OBS-TT-A-" + _tag(), "2026-10-01T12:00:00+05:30"),  # 06:30Z: first
        ("OBS-TT-B-" + _tag(), "2026-10-01T08:00:00Z"),  # 08:00Z: second
        ("OBS-TT-C-" + _tag(), "2026-10-01T07:00:00"),  # 07:00Z, no offset: between
    ]
    for obs_id, effective in sent:
        response = client.post(
            "/healthcare/observations",
            headers=ADMIN,
            json={
                "resourceType": "Observation",
                "id": obs_id,
                "status": "final",
                "code": {"coding": [{"system": "http://loinc.org", "code": "8867-4", "display": "Heart rate"}]},
                "subject": {"reference": f"Patient/{mrn}"},
                "effectiveDateTime": effective,
                "valueQuantity": {"value": 70.0, "unit": "beats/min", "code": "/min"},
            },
        )
        assert response.status_code == 201, response.text
        assert response.json()["effectiveDateTime"] == effective

    listed = client.get("/healthcare/observations", headers=ADMIN, params={"patient_id": mrn}).json()
    # Real time order (a text sort would put 07:00, 08:00, 12:00+05:30).
    assert [(o["id"], o["effectiveDateTime"]) for o in listed] == [sent[0], sent[2], sent[1]]


def test_observation_with_partial_fhir_date_is_still_accepted(client):
    """FHIR dateTime allows "2026-05"; it is kept as text, its timestamp stays NULL."""
    mrn = f"MRN-TT-{_tag()}"
    response = client.post(
        "/healthcare/observations",
        headers=ADMIN,
        json={
            "resourceType": "Observation",
            "id": "OBS-TT-P-" + _tag(),
            "code": {"coding": [{"system": "http://loinc.org", "code": "8867-4", "display": "Heart rate"}]},
            "subject": {"reference": f"Patient/{mrn}"},
            "effectiveDateTime": "2026-05",
        },
    )
    assert response.status_code == 201, response.text
    listed = client.get("/healthcare/observations", headers=ADMIN, params={"patient_id": mrn}).json()
    assert [o["effectiveDateTime"] for o in listed] == ["2026-05"]


# --- overlap rules ------------------------------------------------------------------------


def test_overlapping_slot_of_same_practitioner_is_refused_with_409(client):
    practitioner = _practitioner()
    assert _book(client, _appointment(practitioner, "2034-03-01T09:00:00Z", "2034-03-01T10:00:00Z")).status_code == 201

    clash = _book(client, _appointment(practitioner, "2034-03-01T09:30:00Z", "2034-03-01T10:30:00Z"))
    assert clash.status_code == 409
    assert clash.json() == {
        "detail": (
            f"Practitioner calendar conflict: Practitioner '{practitioner}' is already booked "
            "between 2034-03-01T09:00:00Z and 2034-03-01T10:00:00Z."
        )
    }


def test_overlap_is_found_across_utc_offsets(client):
    """10:30+01:00 is 09:30Z: inside 09:00Z-10:00Z although the texts sort apart."""
    practitioner = _practitioner()
    assert _book(client, _appointment(practitioner, "2034-03-02T09:00:00Z", "2034-03-02T10:00:00Z")).status_code == 201

    clash = _book(client, _appointment(practitioner, "2034-03-02T10:30:00+01:00", "2034-03-02T11:30:00+01:00"))
    assert clash.status_code == 409, clash.text


def test_back_to_back_and_other_practitioner_slots_are_allowed(client):
    practitioner = _practitioner()
    assert _book(client, _appointment(practitioner, "2034-03-03T09:00:00Z", "2034-03-03T10:00:00Z")).status_code == 201
    # Ends exactly when the first starts / starts exactly when it ends: no overlap.
    assert _book(client, _appointment(practitioner, "2034-03-03T08:00:00Z", "2034-03-03T09:00:00Z")).status_code == 201
    assert _book(client, _appointment(practitioner, "2034-03-03T10:00:00Z", "2034-03-03T11:00:00Z")).status_code == 201
    assert (
        _book(client, _appointment(_practitioner(), "2034-03-03T09:00:00Z", "2034-03-03T10:00:00Z")).status_code == 201
    )


@pytest.mark.parametrize(
    ("start", "end", "field"),
    [("next tuesday", "2034-03-04T10:00:00Z", "start"), ("2034-03-04T09:00:00Z", "", "end")],
)
def test_appointment_time_that_is_not_iso_8601_is_a_422(client, start, end, field):
    response = _book(client, _appointment(_practitioner(), start, end))
    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"] == ["body", field]


def test_appointment_ending_before_it_starts_is_a_422(client):
    response = _book(client, _appointment(_practitioner(), "2034-03-05T10:00:00Z", "2034-03-05T09:00:00Z"))
    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"] == ["body", "end"]


def test_database_guard_catches_a_clash_the_router_check_missed(client, monkeypatch):
    """Two instances can both pass the read check; the second insert must still be a 409.

    The read check is disabled for the second request. On PostgreSQL the
    exclusion constraint refuses the row; nothing else stops it there.
    """
    practitioner = _practitioner()
    assert _book(client, _appointment(practitioner, "2034-03-06T09:00:00Z", "2034-03-06T10:00:00Z")).status_code == 201

    real_find = healthcare_router._find_practitioner_clash
    calls = []

    def miss_first_time(*args, **kwargs):
        calls.append(1)
        return None if len(calls) == 1 else real_find(*args, **kwargs)

    monkeypatch.setattr(healthcare_router, "_find_practitioner_clash", miss_first_time)
    second = _book(client, _appointment(practitioner, "2034-03-06T09:15:00Z", "2034-03-06T09:45:00Z"))
    if ON_POSTGRES:
        assert second.status_code == 409, second.text
        assert second.json()["detail"].startswith(f"Practitioner calendar conflict: Practitioner '{practitioner}'")
    else:
        # SQLite has no exclusion constraint; there one process lock serialises bookings.
        assert second.status_code == 201, second.text


# --- PostgreSQL: a real race between two writers ------------------------------------------

if ON_POSTGRES:

    def _wait_for_lock_waiter(timeout: float = 10.0) -> bool:
        """True once another backend of this database waits on a lock (the blocked insert)."""
        deadline = time.monotonic() + timeout
        with engine.connect() as conn:
            while time.monotonic() < deadline:
                waiting = conn.execute(
                    text(
                        "SELECT count(*) FROM pg_stat_activity "
                        "WHERE datname = current_database() AND wait_event_type = 'Lock' "
                        "AND pid <> pg_backend_pid()"
                    )
                ).scalar()
                if waiting:
                    return True
                conn.rollback()
                time.sleep(0.05)
        return False

    def _hold_uncommitted_booking(practitioner: str, start: str, end: str):
        """Another app instance mid-request: its row is inserted but not committed yet."""
        mrn = f"MRN-TT-RACE-{_tag()}"
        with SessionLocal() as db:
            db.add(
                HealthcarePatientModel(
                    id=mrn, family_name="Race", given_names=["R"], gender="unknown", birth_date="1990-01-01"
                )
            )
            db.commit()
        session = SessionLocal()
        session.add(
            HealthcareAppointmentModel(
                id=f"APPT-TT-RACE-{_tag()}",
                patient_id=mrn,
                practitioner_ref=practitioner,
                start_time=start,
                end_time=end,
                start_at=parse_utc_instant(start),
                end_at=parse_utc_instant(end),
                status="booked",
            )
        )
        session.flush()
        return session

    def _post_in_thread(client, body: dict) -> tuple[threading.Thread, dict]:
        result: dict = {}

        def run():
            result["response"] = _book(client, body)

        thread = threading.Thread(target=run)
        thread.start()
        return thread, result

    def _active_bookings(practitioner: str) -> int:
        with SessionLocal() as db:
            return len(
                db.execute(
                    select(HealthcareAppointmentModel.id).where(
                        HealthcareAppointmentModel.practitioner_ref == practitioner
                    )
                ).all()
            )

    def test_concurrent_bookings_of_one_slot_exactly_one_wins(client):
        practitioner = _practitioner()
        start, end = "2034-04-01T09:00:00Z", "2034-04-01T09:30:00Z"
        other_instance = _hold_uncommitted_booking(practitioner, start, end)
        try:
            # The API's read check cannot see the uncommitted row, so its insert
            # reaches the database and waits on the exclusion constraint.
            thread, result = _post_in_thread(client, _appointment(practitioner, start, end))
            assert _wait_for_lock_waiter(), "the API insert never waited on the other booking"
            other_instance.commit()
        finally:
            other_instance.close()
        thread.join(timeout=30)
        assert not thread.is_alive()

        response = result["response"]
        assert response.status_code == 409, response.text
        assert response.json() == {
            "detail": (
                f"Practitioner calendar conflict: Practitioner '{practitioner}' is already booked "
                f"between {start} and {end}."
            )
        }
        assert _active_bookings(practitioner) == 1

    def test_concurrent_booking_wins_when_the_other_writer_rolls_back(client):
        practitioner = _practitioner()
        start, end = "2034-04-02T09:00:00Z", "2034-04-02T09:30:00Z"
        other_instance = _hold_uncommitted_booking(practitioner, start, end)
        try:
            thread, result = _post_in_thread(client, _appointment(practitioner, start, end))
            assert _wait_for_lock_waiter(), "the API insert never waited on the other booking"
            other_instance.rollback()
        finally:
            other_instance.close()
        thread.join(timeout=30)

        assert result["response"].status_code == 201, result["response"].text
        assert _active_bookings(practitioner) == 1

    def test_cancelled_booking_frees_the_slot_in_the_database(client):
        practitioner = _practitioner()
        start, end = "2034-04-03T09:00:00Z", "2034-04-03T09:30:00Z"
        first = _appointment(practitioner, start, end)
        assert _book(client, first).status_code == 201
        with SessionLocal() as db:
            db.get(HealthcareAppointmentModel, first["id"]).status = "cancelled"
            db.commit()

        assert _book(client, _appointment(practitioner, start, end)).status_code == 201

    def test_exclusion_constraint_refuses_overlap_written_outside_the_api():
        practitioner = _practitioner()
        mrn = f"MRN-TT-DB-{_tag()}"
        with SessionLocal() as db:
            db.add(
                HealthcarePatientModel(
                    id=mrn, family_name="Db", given_names=["D"], gender="unknown", birth_date="1990-01-01"
                )
            )
            db.commit()

        def row(start: str, end: str) -> HealthcareAppointmentModel:
            return HealthcareAppointmentModel(
                id=f"APPT-TT-DB-{_tag()}",
                patient_id=mrn,
                practitioner_ref=practitioner,
                start_time=start,
                end_time=end,
                start_at=parse_utc_instant(start),
                end_at=parse_utc_instant(end),
                status="booked",
            )

        with SessionLocal() as db:
            db.add(row("2034-04-04T09:00:00Z", "2034-04-04T10:00:00Z"))
            db.commit()
            db.add(row("2034-04-04T09:59:00Z", "2034-04-04T10:30:00Z"))
            with pytest.raises(Exception) as excinfo:
                db.commit()
            assert getattr(excinfo.value.orig, "sqlstate", None) == "23P01"
            db.rollback()


def test_observation_effective_at_is_stored_in_utc(client, db_session):
    mrn = f"MRN-TT-{_tag()}"
    obs_id = "OBS-TT-U-" + _tag()
    client.post(
        "/healthcare/observations",
        headers=ADMIN,
        json={
            "resourceType": "Observation",
            "id": obs_id,
            "code": {"coding": [{"system": "http://loinc.org", "code": "8867-4", "display": "Heart rate"}]},
            "subject": {"reference": f"Patient/{mrn}"},
            "effectiveDateTime": "2026-10-01T12:00:00+05:30",
        },
    )
    row = db_session.get(HealthcareObservationModel, obs_id)
    assert row.effective_date_time == "2026-10-01T12:00:00+05:30"
    assert _as_utc(row.effective_at) == datetime(2026, 10, 1, 6, 30, tzinfo=timezone.utc)
