"""Regression tests for defects found by the API fuzz gate (qa-engine/api_fuzz.py).

Each test replays the input Schemathesis generated and asserts the API now
answers with a client error in the documented ``HTTPValidationError`` shape
(or the correct result), never a 500. Entries for these findings were removed
from ``.qa/api-fuzz-known-issues.json`` in the same change.
"""

import ast
import inspect
import textwrap

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.exc import DataError

from app.core.errors import register_error_handlers
from app.routers import ai as ai_router
from domains.telecom.factories import SubscriberFactory
from domains.telecom.models import SubscriptionStatus
from tests.conftest import authenticated

INT32_OVERFLOW = 2_254_506_165  # > PostgreSQL INTEGER max (2147483647)


def assert_validation_error(resp):
    assert resp.status_code == 422, resp.text
    detail = resp.json()["detail"]
    assert isinstance(detail, list) and detail
    for item in detail:
        assert {"loc", "msg", "type"} <= set(item)
        assert isinstance(item["loc"], list)


# --- database rejects a value (integer overflow, VARCHAR overflow, NUL) ------


def test_database_value_errors_become_structured_422_without_leaking_the_value():
    app = FastAPI()
    register_error_handlers(app)

    @app.get("/boom")
    def boom():
        raise DataError("SELECT secret-value", {}, Exception("integer out of range: 31337"))

    resp = TestClient(app).get("/boom")
    assert_validation_error(resp)
    assert resp.json()["detail"][0]["type"] == "value_error.storage"
    assert "31337" not in resp.text and "secret-value" not in resp.text


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("get", f"/bookings/{INT32_OVERFLOW}", None),
        ("post", f"/bookings/{INT32_OVERFLOW}/cancel", None),
        ("get", f"/payments/{INT32_OVERFLOW}", None),
        ("get", "/qa/production/incidents?status=OPEN%00", None),
        ("get", "/quality-gate/runs?policy=A%00B", None),
        ("get", "/quality-gate/runs/A%00B", None),
        ("get", "/search/flights?origin=A%00B&destination=SKG", None),
        (
            "post",
            "/qa/production/observations",
            {"source": "x" * 81, "signal": "latency", "status": "degraded", "summary": "fuzz regression"},
        ),
        (
            "post",
            "/qa/requirements/analyze",
            {"requirement": "Users can cancel a booking", "requirement_id": "R" * 81, "domain": "d" * 41},
        ),
    ],
)
def test_out_of_range_ids_and_oversized_text_are_client_errors(client, method, path, body):
    with authenticated(client):
        resp = client.request(method.upper(), path, json=body)
    # SQLite (offline runs) accepts these values, PostgreSQL (CI) rejects them.
    assert resp.status_code < 500, resp.text
    if resp.status_code == 422:
        assert_validation_error(resp)


# --- logic defects ------------------------------------------------------------


def test_ecommerce_defect_catalog_lists_ids(client):
    with authenticated(client):
        resp = client.get("/ecommerce/defects")
    assert resp.status_code == 200, resp.text
    defects = resp.json()
    ids = [d["id"] for d in defects]
    assert ids and all(ids) and len(set(ids)) == len(ids)


@pytest.mark.parametrize("dom", ["", "plain text", "<div><button>Pay</button>", "<a>x</a>"])
def test_self_heal_selector_handles_any_dom_snippet(client, dom):
    payload = {"broken_selector": "#pay", "dom_snippet": dom, "failure_message": "", "target_action": "click"}
    resp = client.post("/qa/self-heal/selector", json=payload)
    assert resp.status_code == 200, resp.text


def test_invalid_sim_swap_is_rejected_and_keeps_the_active_sim(client):
    sub = SubscriberFactory.build(index=77)
    with authenticated(client):
        assert client.post("/telecom/subscribers", json=sub.model_dump(mode="json")).status_code == 201
        resp = client.post(f"/telecom/subscribers/{sub.msisdn}/sim-swap", json={"new_iccid": "", "new_imsi": "1"})
        assert_validation_error(resp)
        assert {tuple(e["loc"]) for e in resp.json()["detail"]} <= {("body", "new_iccid"), ("body", "new_imsi")}
        profile = client.get(f"/telecom/subscribers/{sub.msisdn}").json()
    assert profile["sim"]["is_active"] is True


@pytest.mark.parametrize(
    ("path", "payload"),
    [
        (
            "/healthcare/dosage/calculate",
            {"patient_id": "P-1", "drug_name": "x", "patient_weight_kg": 9.5, "recommended_mg_per_kg": 7.99e307},
        ),
        ("/fintech/exchange/calculate", {"amount": 1.6e307, "from_currency": "USD", "to_currency": "JPY"}),
    ],
)
def test_numeric_overflow_is_a_client_error_not_null(client, path, payload):
    with authenticated(client):
        resp = client.post(path, json=payload)
    assert_validation_error(resp)
    assert resp.json()["detail"][0]["type"] == "value_error.overflow"


def test_remediation_route_does_not_run_on_the_event_loop():
    # It runs pytest subprocesses for seconds; as `async def` it stalled every
    # other request. FastAPI runs plain `def` routes in its threadpool.
    source = textwrap.dedent(inspect.getsource(ai_router.remediate_defect_endpoint))
    assert isinstance(ast.parse(source).body[0], ast.FunctionDef)


# --- handler-raised 422s use the documented HTTPValidationError shape --------

SHORT_IBAN_TRANSFER = {
    "message_id": "MSG-1",
    "instruction_id": "INS-1",
    "debtor_name": "Synthetic Debtor",
    "debtor_iban": "DE1",
    "debtor_agent_bic": "BICDEXXX",
    "creditor_name": "Synthetic Creditor",
    "creditor_iban": "DE2",
    "creditor_agent_bic": "BICDEXXX",
    "instructed_amount": 10.0,
}


@pytest.mark.parametrize(
    "path, body, message",
    [
        ("/ai/rag/query", {"question": "a"}, "at least 3 characters"),
        ("/fintech/transfers", {}, "Invalid transfer parameters"),
        ("/fintech/transfers/swift", SHORT_IBAN_TRANSFER, "IBAN must contain"),
        ("/healthcare/patients", {}, "Patient Contract Validation Failure"),
        ("/healthcare/observations", {}, "Observation Contract Validation Failure"),
        ("/healthcare/appointments", {}, "Appointment Contract Validation Failure"),
    ],
)
def test_handler_validation_errors_match_the_documented_422_shape(client, path, body, message):
    # SWIFT transfers are QA-staff only (roadmap P1-6); the rest act as the passenger.
    email = "qa@qahub.io" if path == "/fintech/transfers/swift" else "passenger@qahub.io"
    with authenticated(client, email):
        resp = client.post(path, json=body)
    assert_validation_error(resp)
    assert message in resp.json()["detail"][0]["msg"]


def test_illegal_subscriber_transition_uses_the_documented_422_shape(client):
    sub = SubscriberFactory.build(61, status=SubscriptionStatus.CANCELLED)
    with authenticated(client):
        assert client.post("/telecom/subscribers", json=sub.model_dump(mode="json")).status_code == 201
        resp = client.post(
            f"/telecom/subscribers/{sub.msisdn}/status",
            json={"target_status": SubscriptionStatus.ACTIVE.value},
        )
    assert_validation_error(resp)
    assert resp.json()["detail"][0]["loc"] == ["body", "target_status"]
