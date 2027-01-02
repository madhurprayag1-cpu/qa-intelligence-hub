"""The browser-only FinTech demo (frontend/src/demo/fintechDemo.ts) must give the same answers as the real API.

Both sides run the scenarios in frontend/src/demo/fintechScenarios.json; this test compares the real API with the
stored expectations, and fintechDemo.test.ts compares the demo with the same expectations.
Regenerate them with UPDATE_DEMO_EXPECT=1 after a deliberate rule change, and update fintechDemo.ts to match.
"""

import json
import os
import secrets
from pathlib import Path

import pytest
from tests.conftest import authenticated

PATH = Path(__file__).resolve().parents[2] / "frontend/src/demo/fintechScenarios.json"
DATA = json.loads(PATH.read_text())


def observe(client, scenario) -> list[dict]:
    made: list[dict] = []  # accounts of this run, oldest first
    out: list[dict] = []

    def index_of(account_id):
        return next((i for i, a in enumerate(made) if a["account_id"] == account_id), None)

    def do(step):
        op = step["op"]
        if op == "create":
            account = {
                "account_id": step.get("id") or "ACC-" + secrets.token_hex(6).upper(),
                "iban": "US" + "".join(str(secrets.randbelow(10)) for _ in range(18)),
                "bic_swift": step.get("bic", "CHASUS33XXX"),
                "account_holder": step["holder"],
                "email": "alex@example.org",
                "account_type": step["type"],
                "currency": step["currency"],
                "balance": step["balance"],
                "kyc_tier": step["tier"],
                "is_active": step.get("active", True),
            }
            if "reuse_id" in step:
                account["account_id"] = made[step["reuse_id"]]["account_id"]
            if "reuse_iban" in step:
                account["iban"] = made[step["reuse_iban"]]["iban"]
            r = client.post("/fintech/accounts", json=account)
            if r.status_code != 201:
                return {"op": op, "code": r.status_code}
            made.append(account)
            body = r.json()
            return {
                "op": op,
                "code": 201,
                "balance": body["balance"],
                "currency": body["currency"],
                "kyc_tier": body["kyc_tier"],
                "account_type": body["account_type"],
                "is_active": body["is_active"],
            }
        if op == "transfer":
            ids = [a["account_id"] for a in made]
            unknown = "ACC-NOPE-0000"
            src = ids[step["from"]] if step["from"] >= 0 else unknown
            dst = ids[step["to"]] if step["to"] >= 0 else unknown
            body = {"source_account_id": src, "destination_account_id": dst, "amount": step["amount"]}
            if "currency" in step:
                body["currency"] = step["currency"]
            r = client.post("/fintech/transfers", json=body)
            if r.status_code != 201:
                return {"op": op, "code": r.status_code}
            b = r.json()
            return {
                "op": op,
                "code": 201,
                "status": b["status"],
                "currency": b["currency"],
                "source_new_balance": b["source_new_balance"],
                "dest_new_balance": b["dest_new_balance"],
            }
        if op == "listacc":
            rows = client.get("/fintech/accounts").json()
            mine = [(index_of(a["account_id"]), a["balance"]) for a in rows if index_of(a["account_id"]) is not None]
            return {"op": op, "accounts": [list(pair) for pair in mine]}
        if op == "txns":
            rows = client.get(f"/fintech/transactions/{made[step['account']]['account_id']}").json()
            return {
                "op": op,
                "transactions": [
                    [t["amount"], index_of(t["source_account_id"]), index_of(t["destination_account_id"]), t["status"]]
                    for t in rows
                ],
            }
        raise AssertionError(op)

    with authenticated(client):
        for step in scenario["steps"]:
            out.append(do(step))
    return out


@pytest.mark.requirement("REQ-FT-LEDGER-001")
@pytest.mark.parametrize("index", range(len(DATA["scenarios"])))
def test_demo_fintech_scenarios_match_the_real_api(client, index):
    scenario = DATA["scenarios"][index]
    observed = observe(client, scenario)
    if os.environ.get("UPDATE_DEMO_EXPECT") == "1":
        scenario["expect"] = observed
        PATH.write_text(json.dumps(DATA, indent=1) + "\n")
    assert observed == scenario["expect"], scenario["name"]
