"""PostgreSQL is the source of truth for Telecom lines (roadmap P1-3) and SIM swap input caps (P2-9).

Serverless instances do not share memory: a line provisioned, suspended,
swapped or rated on one instance is a database row the next instance never
saw in ``_SUBSCRIBER_STORE``. "Another instance" is simulated by clearing
that store, or by changing the row directly, while the row stays in the DB.
"""

from __future__ import annotations

import secrets
from decimal import Decimal

import pytest

from app.main import app
from app.models.telecom import TelecomSubscriberModel
from app.routers import telecom
from domains.telecom.factories import PlanFactory
from tests.conftest import auth_headers

OWNER = auth_headers("passenger@qahub.io")
QA_STAFF = auth_headers("qa@qahub.io")


def _numbers() -> dict:
    n = secrets.randbelow(10**9)
    return {"msisdn": f"+1646{n:09d}"[:13], "iccid": f"89011{n:014d}", "imsi": f"310410{n:09d}"}


def _line_body(plan: dict | None = None, **overrides) -> dict:
    nums = _numbers()
    body = {
        "subscriber_id": f"SUB-DBT-{nums['imsi'][-9:]}",
        "msisdn": nums["msisdn"],
        "sim": {"iccid": nums["iccid"], "imsi": nums["imsi"]},
        "plan": plan or PlanFactory.get_plan("PLAN-PREPAID-STARTER").model_dump(mode="json"),
        "status": "active",
        "balance": 40.0,
        "roaming_allowed": False,
    }
    body.update(overrides)
    return body


def _provision(client, **overrides) -> dict:
    body = _line_body(**overrides)
    resp = client.post("/telecom/subscribers", json=body, headers=OWNER)
    assert resp.status_code == 201, resp.text
    return body


def _row(db, msisdn: str) -> TelecomSubscriberModel:
    db.expire_all()
    return db.query(TelecomSubscriberModel).filter(TelecomSubscriberModel.msisdn == msisdn).one()


def _cold_instance() -> None:
    """What a new serverless instance starts with: empty module stores, same database."""
    telecom._SUBSCRIBER_STORE.clear()
    telecom._CDR_STORE.clear()
    telecom._PROCESSED_CDR_KEYS.clear()


def _new_sim() -> dict:
    nums = _numbers()
    return {"new_iccid": nums["iccid"], "new_imsi": nums["imsi"]}


def test_profile_of_a_line_provisioned_on_another_instance(client):
    line = _provision(client)
    _cold_instance()

    resp = client.get(f"/telecom/subscribers/{line['msisdn']}", headers=OWNER)

    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["msisdn"] == line["msisdn"]
    assert body["status"] == "active"
    assert body["balance"] == 40.0
    assert body["plan"]["plan_id"] == "PLAN-PREPAID-STARTER"
    assert body["sim"]["iccid"] == line["sim"]["iccid"]
    assert body["sim"]["imsi"] == line["sim"]["imsi"][:6] + "*********"
    assert body["sim"]["puk_code"] == "********"


def test_status_swap_and_rating_work_for_a_line_from_another_instance(client, db_session):
    line = _provision(client, roaming_allowed=True)
    msisdn = line["msisdn"]

    _cold_instance()
    suspended = client.post(f"/telecom/subscribers/{msisdn}/status", json={"target_status": "suspended"}, headers=OWNER)
    assert suspended.status_code == 200, suspended.text
    assert _row(db_session, msisdn).status == "suspended"

    _cold_instance()
    active = client.post(f"/telecom/subscribers/{msisdn}/status", json={"target_status": "active"}, headers=OWNER)
    assert active.status_code == 200, active.text

    _cold_instance()
    sim = _new_sim()
    swap = client.post(f"/telecom/subscribers/{msisdn}/sim-swap", json=sim, headers=OWNER)
    assert swap.status_code == 200, swap.text
    assert _row(db_session, msisdn).iccid == sim["new_iccid"]

    _cold_instance()
    cdr = {
        "cdr_id": f"CDR-DBT-{secrets.token_hex(6)}",
        "msisdn": msisdn,
        "destination": "+14155550111",
        "call_type": "SMS",
        "zone": "international",
    }
    rated = client.post("/telecom/cdr/rate", json={"cdr": cdr}, headers=OWNER)
    assert rated.status_code == 200, rated.text
    assert rated.json()["rated_amount"] == 0.25
    assert rated.json()["balance_remaining"] == 39.75
    assert _row(db_session, msisdn).balance == Decimal("39.75")


def test_cached_line_shows_changes_made_on_another_instance(client, db_session):
    line = _provision(client)
    msisdn = line["msisdn"]
    assert msisdn in telecom._SUBSCRIBER_STORE  # this instance cached it

    # Another instance suspended the line, swapped its SIM and billed it.
    other = _new_sim()
    row = _row(db_session, msisdn)
    row.status, row.iccid, row.imsi, row.balance = "suspended", other["new_iccid"], other["new_imsi"], Decimal("12.34")
    db_session.commit()

    body = client.get(f"/telecom/subscribers/{msisdn}", headers=OWNER).json()
    assert (body["status"], body["sim"]["iccid"], body["balance"]) == ("suspended", other["new_iccid"], 12.34)

    # The state machine starts from the stored status: suspended -> active is legal.
    resumed = client.post(f"/telecom/subscribers/{msisdn}/status", json={"target_status": "active"}, headers=OWNER)
    assert resumed.status_code == 200, resumed.text
    assert resumed.json()["balance"] == 12.34


def test_a_custom_plan_line_still_answers_on_another_instance(client):
    custom = PlanFactory.get_plan("PLAN-PREPAID-STARTER").model_dump(mode="json")
    custom.update(plan_id=f"PLAN-CUSTOM-{secrets.token_hex(3).upper()}", name="Custom")
    line = _provision(client, plan=custom)
    _cold_instance()

    resp = client.get(f"/telecom/subscribers/{line['msisdn']}", headers=OWNER)

    assert resp.status_code == 200, resp.text
    assert resp.json()["plan"]["plan_id"] == custom["plan_id"]


def test_reprovisioning_stores_what_the_route_returns(client, db_session):
    line = _provision(client)
    again = {
        **line,
        "balance": 75.5,
        "roaming_allowed": True,
        "sim": {"iccid": _numbers()["iccid"], "imsi": line["sim"]["imsi"]},
    }
    assert client.post("/telecom/subscribers", json=again, headers=OWNER).status_code == 201

    row = _row(db_session, line["msisdn"])
    assert (row.balance, row.roaming_allowed, row.iccid) == (Decimal("75.50"), True, again["sim"]["iccid"])


def test_reset_clears_memory_but_the_stored_line_still_answers(client):
    line = _provision(client)
    assert client.post("/telecom/reset", headers=QA_STAFF).status_code == 200
    assert telecom._SUBSCRIBER_STORE == {}

    resp = client.get(f"/telecom/subscribers/{line['msisdn']}", headers=OWNER)
    assert resp.status_code == 200, resp.text


def test_unknown_line_is_still_404_on_a_cold_instance(client):
    _cold_instance()
    missing = "+16469999999"
    resp = client.get(f"/telecom/subscribers/{missing}", headers=OWNER)
    assert resp.status_code == 404
    assert resp.json()["detail"] == f"Subscriber {missing} not found"


# ---------------------------------------------------------------------------
# P2-9: SIM swap input caps
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "field, value",
    [
        pytest.param("new_iccid", "8" * 33, id="iccid-too-long"),
        pytest.param("new_imsi", "3" * 33, id="imsi-too-long"),
        pytest.param("idempotency_key", "k" * 129, id="idempotency-key-too-long"),
    ],
)
@pytest.mark.parametrize("defect", [None, "DEF-TC-001"], ids=["normal", "sim-swap-race-defect"])
def test_sim_swap_rejects_oversized_fields(client, field, value, defect):
    line = _provision(client)
    headers = {**OWNER, **({"X-Simulate-Defect": defect} if defect else {})}
    body = {**_new_sim(), field: value}

    resp = client.post(f"/telecom/subscribers/{line['msisdn']}/sim-swap", json=body, headers=headers)

    assert resp.status_code == 422, resp.text
    assert resp.json()["detail"][0]["loc"] == ["body", field]


def test_sim_swap_accepts_fields_at_the_cap(client):
    line = _provision(client)
    body = {**_new_sim(), "idempotency_key": "k" * 128}
    resp = client.post(f"/telecom/subscribers/{line['msisdn']}/sim-swap", json=body, headers=OWNER)
    assert resp.status_code == 200, resp.text


def test_sim_swap_caps_are_documented_without_tightening_the_published_schema():
    """The OpenAPI gate counts a new maxLength as breaking; the caps are stated in the descriptions."""
    props = app.openapi()["components"]["schemas"]["SIMSwapRequest"]["properties"]
    for name in ("new_iccid", "new_imsi", "idempotency_key"):
        assert "maxLength" not in str(props[name]), props[name]
        assert "characters" in props[name]["description"], props[name]
