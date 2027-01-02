"""The browser-only telecom demo (frontend/src/demo/telecomDemo.ts) must give the same answers as the real API.

Both sides run the scenarios in frontend/src/demo/telecomScenarios.json; this test compares the real API with the
stored expectations, and telecomDemo.test.ts compares the demo with the same expectations.
Regenerate them with UPDATE_DEMO_EXPECT=1 after a deliberate rule change, and update telecomDemo.ts to match.
"""

import json
import os
import secrets
from pathlib import Path

import pytest
from tests.conftest import authenticated

PATH = Path(__file__).resolve().parents[2] / "frontend/src/demo/telecomScenarios.json"
DATA = json.loads(PATH.read_text())


def _digits(n: int) -> str:
    return "".join(str(secrets.randbelow(10)) for _ in range(n))


def observe(client, scenario) -> list[dict]:
    setup = scenario["setup"]
    plan = next(p for p in client.get("/telecom/plans").json() if p["plan_id"] == setup["plan"])
    msisdn = "+1" + _digits(10)
    iccid, imsi = "8900101" + _digits(13), "00101" + _digits(10)
    out: list[dict] = []

    def do(step):
        op = step["op"]
        if op == "create":
            r = client.post(
                "/telecom/subscribers",
                json={
                    "subscriber_id": "SUB-" + msisdn[1:],
                    "msisdn": msisdn,
                    "sim": {"iccid": iccid, "imsi": imsi},
                    "plan": plan,
                    "status": setup["status"],
                    "balance": setup["balance"],
                    "roaming_allowed": setup["roaming"],
                },
            )
            return {
                "op": op,
                "code": r.status_code,
                **({"status": r.json()["status"], "balance": r.json()["balance"]} if r.status_code == 201 else {}),
            }
        if op == "status":
            r = client.post(f"/telecom/subscribers/{msisdn}/status", json={"target_status": step["target"]})
            return {"op": op, "code": r.status_code, **({"status": r.json()["status"]} if r.status_code == 200 else {})}
        if op == "swap":
            body = {
                "new_iccid": step["iccid"].replace("{D13}", _digits(13)),
                "new_imsi": step["imsi"].replace("{D10}", _digits(10)),
            }
            r = client.post(f"/telecom/subscribers/{msisdn}/sim-swap", json=body)
            return {"op": op, "code": r.status_code, **({"status": r.json()["status"]} if r.status_code == 200 else {})}
        if op == "rate":
            cdr = {
                "cdr_id": "CDR-" + _digits(12),
                "msisdn": msisdn,
                "destination": step["destination"],
                "call_type": step["call_type"],
                "zone": step["zone"],
                "duration_seconds": step["duration_seconds"],
                "bytes_transferred": step["bytes_transferred"],
            }
            r = client.post("/telecom/cdr/rate", json={"cdr": cdr})
            body = r.json()
            return {
                "op": op,
                "code": r.status_code,
                **(
                    {
                        "rated_amount": body["rated_amount"],
                        "balance_remaining": body["balance_remaining"],
                        "status": body["status"],
                    }
                    if r.status_code == 200
                    else {}
                ),
            }
        if op == "get":
            r = client.get(f"/telecom/subscribers/{msisdn}")
            sim = r.json()["sim"]
            return {
                "op": op,
                "code": r.status_code,
                "status": r.json()["status"],
                "imsi_masked": sim["imsi"].endswith("*********") and len(sim["imsi"]) == 15,
                "puk": sim["puk_code"],
                "balance": r.json()["balance"],
            }
        if op == "cdrs":
            r = client.get(f"/telecom/subscribers/{msisdn}/cdrs")
            return {"op": op, "code": r.status_code, "amounts": [c["rated_amount"] for c in r.json()]}
        raise AssertionError(op)

    with authenticated(client):
        out.append(do({"op": "create"}))
        for step in scenario["steps"]:
            out.append(do(step))
    return out


@pytest.mark.requirement("REQ-TC-RATING-001")
@pytest.mark.parametrize("index", range(len(DATA["scenarios"])))
def test_demo_telecom_scenarios_match_the_real_api(client, index):
    scenario = DATA["scenarios"][index]
    observed = observe(client, scenario)
    if os.environ.get("UPDATE_DEMO_EXPECT") == "1":
        scenario["expect"] = observed
        PATH.write_text(json.dumps(DATA, indent=1) + "\n")
    assert observed == scenario["expect"], scenario["name"]
