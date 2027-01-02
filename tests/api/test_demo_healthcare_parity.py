"""The browser-only healthcare demo (frontend/src/demo/healthcareDemo.ts) must give the same answers as the real API.

Both sides run the scenarios in frontend/src/demo/healthcareScenarios.json; this test compares the real API with the
stored expectations, and healthcareDemo.test.ts compares the demo with the same expectations.
Regenerate them with UPDATE_DEMO_EXPECT=1 after a deliberate rule change, and update healthcareDemo.ts to match.
"""

import json
import os
import secrets
from pathlib import Path

import pytest
from tests.conftest import authenticated

PATH = Path(__file__).resolve().parents[2] / "frontend/src/demo/healthcareScenarios.json"
DATA = json.loads(PATH.read_text())


def observe(client, scenario) -> list[dict]:
    # A far-future day of its own, so earlier runs on the same database cannot collide.
    date = f"{2200 + secrets.randbelow(700)}-{1 + secrets.randbelow(12):02d}-{1 + secrets.randbelow(28):02d}"
    state: dict = {}
    out: list[dict] = []

    def do(step):
        op = step["op"]
        if op == "patient":
            r = client.post(
                "/healthcare/patients",
                json={
                    "resourceType": "Patient",
                    "name": [{"family": step["family"], "given": [step["given"]]}],
                    "gender": step["gender"],
                    "birthDate": step["dob"],
                    "telecom": [{"system": "phone", "value": step["phone"]}],
                    "ssn_raw": step["ssn"],
                },
            )
            if r.status_code != 201:
                return {"op": op, "code": r.status_code}
            body = r.json()
            state["patient"] = body["id"]
            return {
                "op": op,
                "code": 201,
                "id_prefix": body["id"].startswith("MRN-HC-"),
                "ssn_masked": body["ssn_masked"],
                "phone_masked": body["phone_masked"],
                "telecom_phone": body["telecom"][0]["value"],
            }
        if op == "listp":
            rows = client.get("/healthcare/patients").json()
            mine = next(p for p in rows if p["id"] == state["patient"])
            return {"op": op, "found": True, "last_name": mine["last_name"], "phone": mine["phone"]}
        if op == "obs":
            r = client.post(
                "/healthcare/observations",
                json={
                    "resourceType": "Observation",
                    "status": "final",
                    "subject": {"reference": f"Patient/{state['patient']}"},
                    "code": {
                        "coding": [{"code": step["code"], "display": step["display"], "system": "http://loinc.org"}]
                    },
                    "effectiveDateTime": "2030-01-01T00:00:00Z",
                    "valueQuantity": {"value": step["value"], "unit": step["unit"]},
                },
            )
            body = r.json()
            return {
                "op": op,
                "code": r.status_code,
                "status": body["status"],
                "subject_ok": body["subject"]["reference"] == f"Patient/{state['patient']}",
            }
        if op == "listo":
            rows = client.get("/healthcare/observations", params={"patient_id": state["patient"]}).json()
            return {"op": op, "codes": sorted(o["code"]["coding"][0]["code"] for o in rows)}
        if op in ("appt", "lista"):
            if op == "lista":
                rows = client.get("/healthcare/appointments").json()
                return {"op": op, "found": any(a["id"] == state["appt"] for a in rows)}
            practitioner = step.get("practitioner", "Practitioner/DR-CHEN-01")
            r = client.post(
                "/healthcare/appointments",
                json={
                    "resourceType": "Appointment",
                    "status": "booked",
                    "start": step["start"].replace("{DATE}", date),
                    "end": step["end"].replace("{DATE}", date),
                    "participant": [
                        {"actor": {"reference": f"Patient/{state['patient']}"}, "status": "accepted"},
                        {"actor": {"reference": practitioner}, "status": "accepted"},
                    ],
                },
            )
            if r.status_code != 201:
                return {"op": op, "code": r.status_code}
            state["appt"] = r.json()["id"]
            return {"op": op, "code": 201, "status": r.json()["status"]}
        raise AssertionError(op)

    with authenticated(client):
        for step in scenario["steps"]:
            out.append(do(step))
    return out


@pytest.mark.requirement("REQ-HC-FHIR-001")
@pytest.mark.parametrize("index", range(len(DATA["scenarios"])))
def test_demo_healthcare_scenarios_match_the_real_api(client, index):
    scenario = DATA["scenarios"][index]
    observed = observe(client, scenario)
    if os.environ.get("UPDATE_DEMO_EXPECT") == "1":
        scenario["expect"] = observed
        PATH.write_text(json.dumps(DATA, indent=1) + "\n")
    assert observed == scenario["expect"], scenario["name"]
