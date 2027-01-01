"""Route x role authorization matrix (gap review M6).

Every API route is called as anonymous and as every role in
backend/app/core/auth.py, in two modes (see authz_matrix_policy.py):

* edge - production edge policy from docs/SECURITY_ENDPOINT_INVENTORY.md;
* app  - the application's own checks with the edge middleware off.

A response counts as denied when it is 401 or 403; in edge mode also the
middleware's 404 {"detail": "Not found"}; for owned records also any 404
(hiding a record from a non-owner is a valid denial). Anything else counts as
allowed. Requests stay hermetic: routes that do not act on an owned record get
a body of the wrong JSON type, so validation rejects them after the auth
dependencies ran and before the handler body can change state. The body-less
reset route (POST /telecom/reset) would wipe shared state, so its reset
function is replaced with a no-op for this test.

Allowed cases must also not be a server error, 405 or 429: an allowed call that
crashes is not evidence the authorization layer let it through correctly.

Cases listed in KNOWN_GAPS run as ``test_authz_known_gap`` instead: they pass
while the gap is still there (the caller is NOT denied) and fail once it is
fixed, telling the developer to delete the KNOWN_GAPS entry. Nothing here is
skipped or xfailed, because the release gate counts those as not passed.
"""

from __future__ import annotations

import itertools
import re
import uuid
from pathlib import Path
from typing import Any, Callable

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from app.core.auth import User
from app.core.config import settings
from app.core.production_safety import ProductionSafetyMiddleware
from app.main import app
from app.routers import qa as qa_router
from app.routers import telecom as telecom_router
from domains.fintech.factories import AccountFactory
from domains.telecom.factories import CDRFactory, SubscriberFactory
from domains.telecom.models import SubscriptionStatus
from tests.conftest import auth_headers, auth_headers_for_user
from tests.helpers.flights import future_flights
from tests.security.authz_matrix_evidence import record_authz_comparison, record_authz_observation
from tests.security.authz_matrix_policy import (
    ANONYMOUS,
    EXPECTED_KNOWN_GAP_COUNTS,
    GAP_REASONS,
    KNOWN_GAPS,
    OTHER_PASSENGER,
    OWNER,
    POLICY,
    Rule,
    expected_allowed,
    identities,
    known_gap_id,
)

INVENTORY = Path(__file__).resolve().parents[2] / "docs" / "SECURITY_ENDPOINT_INVENTORY.md"
MODES = ("edge", "app")
HTTP_METHODS = {"GET", "POST", "PUT", "PATCH", "DELETE"}

ROLE_EMAILS = {
    "passenger": "passenger@qahub.io",
    "qa_engineer": "qa@qahub.io",
    "release_manager": "release@qahub.io",
    "admin": "admin@qahub.io",
}
OTHER_PASSENGER_USER = User(id=9101, email="other.passenger@example.test", name="Other Passenger", role="passenger")
OWNER_HEADERS = auth_headers(ROLE_EMAILS["passenger"])


# --------------------------------------------------------------------------
# Route discovery
# --------------------------------------------------------------------------


def _route_contexts(routes) -> list[Any]:
    """APIRoute objects, including those behind FastAPI's included-router wrappers."""
    found = []
    for route in routes:
        if isinstance(route, APIRoute):
            found.append(route)
        elif hasattr(route, "effective_route_contexts"):
            found.extend(route.effective_route_contexts())
    return found


def app_operations() -> dict[str, Any]:
    """{"METHOD /path": route} for every operation the app serves."""
    operations = {}
    for route in _route_contexts(app.routes):
        if not hasattr(route, "dependant"):
            continue
        path = re.sub(r"\{(\w+):\w+\}", r"{\1}", route.path)
        for method in sorted(set(route.methods) & HTTP_METHODS):
            operations[f"{method} {path}"] = route
    return operations


def inventory_classes() -> dict[str, str]:
    rows = {}
    pattern = re.compile(r"^\| (GET|POST|PUT|PATCH|DELETE) \| `([^`]+)` \| ([^|]+?) \|")
    for line in INVENTORY.read_text(encoding="utf-8").splitlines():
        match = pattern.match(line)
        if match:
            rows[f"{match[1]} {match[2]}"] = match[3].strip()
    return rows


OPERATIONS = app_operations()


def _all_cases():
    for mode in MODES:
        for key in sorted(set(OPERATIONS) & set(POLICY)):
            for identity in identities(mode, POLICY[key]):
                yield mode, key, identity


def _cases():
    """Matrix cases whose expected policy the app meets today."""
    for mode, key, identity in _all_cases():
        if (mode, key, identity) not in KNOWN_GAPS:
            yield pytest.param(mode, key, identity, id=f"{mode}|{key}|{identity}")


def _known_gap_cases():
    """Matrix cases the app gets wrong today (KNOWN_GAPS), one per gap ID."""
    for mode, key, identity in _all_cases():
        if (mode, key, identity) in KNOWN_GAPS:
            yield pytest.param(mode, key, identity, id=known_gap_id(mode, key, identity))


# --------------------------------------------------------------------------
# Records owned by the passenger demo user (app mode, OWNER rows)
# --------------------------------------------------------------------------

# Record ids: a uuid4-derived run prefix plus a fixed base and a counter, so ids
# are deterministic within a run and unique across runs (records left in a shared
# database never collide). Kept below 10**9 so the 9-digit IMSI suffix still fits.
_SEQ_BASE = 5000
_RUN_PREFIX = uuid.uuid4().int % 90_000
_seq = itertools.count(_RUN_PREFIX * 10_000 + _SEQ_BASE)


def _ok(response, what: str) -> dict:
    assert 200 <= response.status_code < 300, f"setup {what}: {response.status_code} {response.text}"
    return response.json()


def _booking(client: TestClient) -> dict:
    flights = future_flights()
    flight = max(flights, key=lambda f: f.get("available_seats", 0))
    return _ok(
        client.post(
            "/bookings",
            headers=OWNER_HEADERS,
            json={
                "flight_id": flight["id"],
                "passenger_name": "Matrix Owner",
                "passenger_email": "passenger@qahub.io",
                "seats": 1,
                "payment_method": "CARD",
            },
        ),
        "booking",
    )


def _paid_booking(client: TestClient) -> dict:
    booking = _booking(client)
    _ok(
        client.post(
            "/payments",
            headers=OWNER_HEADERS,
            json={"booking_id": booking["id"], "method": "CREDIT_CARD"},
        ),
        "payment",
    )
    return booking


def _patient(client: TestClient) -> str:
    patient_id = f"MRN-AZM-{next(_seq)}"
    _ok(
        client.post(
            "/healthcare/patients",
            headers=OWNER_HEADERS,
            json={
                "resourceType": "Patient",
                "id": patient_id,
                "active": True,
                "name": [{"family": "Matrix", "given": ["Owner"]}],
                "gender": "female",
                "birthDate": "1990-01-01",
                "ssn_raw": "123-45-6789",
            },
        ),
        "patient",
    )
    return patient_id


def _account(client: TestClient) -> str:
    account = AccountFactory.build(balance=5000.0)
    _ok(
        client.post("/fintech/accounts", headers=OWNER_HEADERS, json=account.model_dump(mode="json")),
        "account",
    )
    return account.account_id


def _order(client: TestClient) -> str:
    products = client.get("/ecommerce/products").json()
    product = max(products, key=lambda p: p.get("stock_quantity", 0))
    order = _ok(
        client.post(
            "/ecommerce/checkout",
            headers=OWNER_HEADERS,
            json={
                "customer_id": "CUST-101",
                "customer_email": "passenger@qahub.io",
                "items": [
                    {
                        "sku": product["sku"],
                        "product_name": product["name"],
                        "unit_price": product["price"],
                        "quantity": 1,
                    }
                ],
            },
        ),
        "checkout",
    )
    return order["order_id"]


def _subscriber(client: TestClient) -> str:
    subscriber = SubscriberFactory.build(next(_seq), status=SubscriptionStatus.ACTIVE)
    _ok(
        client.post("/telecom/subscribers", headers=OWNER_HEADERS, json=subscriber.model_dump(mode="json")),
        "subscriber",
    )
    return subscriber.msisdn


def _observation(patient_id: str) -> dict:
    return {
        "resourceType": "Observation",
        "id": f"OBS-AZM-{next(_seq)}",
        "status": "final",
        "code": {"coding": [{"system": "http://loinc.org", "code": "8867-4", "display": "Heart rate"}]},
        "subject": {"reference": f"Patient/{patient_id}"},
        "effectiveDateTime": "2026-10-01T10:00:00Z",
        "valueQuantity": {"value": 70.0, "unit": "beats/min", "code": "/min", "system": "http://unitsofmeasure.org"},
    }


def _appointment(patient_id: str) -> dict:
    slot = next(_seq)
    hour, minute = divmod(slot % 1440, 60)
    day = 1 + (slot // 1440) % 28
    start = f"2031-02-{day:02d}T{hour:02d}:{minute:02d}:00Z"
    return {
        "resourceType": "Appointment",
        "id": f"APPT-AZM-{slot}",
        "status": "booked",
        "start": start,
        "end": start.replace(":00Z", ":30Z"),
        "participant": [
            {"actor": {"reference": f"Patient/{patient_id}"}, "status": "accepted"},
            {"actor": {"reference": f"Practitioner/DR-AZM-{slot}"}, "status": "accepted"},
        ],
    }


def _sim_swap() -> dict:
    n = next(_seq)
    return {"new_iccid": f"89310{n:014d}", "new_imsi": f"310261{n:09d}"}


Request = dict[str, Any]
OWNED_RECORD_REQUESTS: dict[str, Callable[[TestClient], Request]] = {
    "GET /bookings/{booking_id}": lambda c: {"path": f"/bookings/{_booking(c)['id']}"},
    "GET /bookings/reference/{reference}": lambda c: {"path": f"/bookings/reference/{_booking(c)['reference']}"},
    "POST /bookings/{booking_id}/cancel": lambda c: {"path": f"/bookings/{_booking(c)['id']}/cancel"},
    "POST /payments": lambda c: {
        "path": "/payments",
        "json": {"booking_id": _booking(c)["id"], "method": "CREDIT_CARD"},
    },
    "GET /payments/{booking_id}": lambda c: {"path": f"/payments/{_paid_booking(c)['id']}"},
    "GET /healthcare/patients/{patient_id}": lambda c: {"path": f"/healthcare/patients/{_patient(c)}"},
    "DELETE /healthcare/patients/{patient_id}/personal-data": lambda c: {
        "path": f"/healthcare/patients/{_patient(c)}/personal-data"
    },
    "GET /healthcare/observations": lambda c: {
        "path": "/healthcare/observations",
        "params": {"patient_id": _patient(c)},
    },
    "POST /healthcare/observations": lambda c: {
        "path": "/healthcare/observations",
        "json": _observation(_patient(c)),
    },
    "POST /healthcare/appointments": lambda c: {
        "path": "/healthcare/appointments",
        "json": _appointment(_patient(c)),
    },
    "GET /fintech/accounts/{account_id}": lambda c: {"path": f"/fintech/accounts/{_account(c)}"},
    "GET /fintech/transactions/{account_id}": lambda c: {"path": f"/fintech/transactions/{_account(c)}"},
    "POST /fintech/transfers": lambda c: {
        "path": "/fintech/transfers",
        "json": {"source_account_id": _account(c), "destination_account_id": _account(c), "amount": 10.0},
    },
    "GET /ecommerce/orders/{order_id}": lambda c: {"path": f"/ecommerce/orders/{_order(c)}"},
    "PUT /ecommerce/orders/{order_id}/status": lambda c: {
        "path": f"/ecommerce/orders/{_order(c)}/status",
        "json": {"status": "PROCESSING"},
    },
    "POST /ecommerce/refunds": lambda c: {
        "path": "/ecommerce/refunds",
        "json": {"return_id": f"RMA-AZM-{next(_seq)}", "order_id": _order(c), "amount": 5.0},
    },
    "GET /telecom/subscribers/{msisdn}": lambda c: {"path": f"/telecom/subscribers/{_subscriber(c)}"},
    "GET /telecom/subscribers/{msisdn}/cdrs": lambda c: {"path": f"/telecom/subscribers/{_subscriber(c)}/cdrs"},
    "POST /telecom/subscribers/{msisdn}/status": lambda c: {
        "path": f"/telecom/subscribers/{_subscriber(c)}/status",
        "json": {"target_status": SubscriptionStatus.SUSPENDED.value},
    },
    "POST /telecom/subscribers/{msisdn}/sim-swap": lambda c: {
        "path": f"/telecom/subscribers/{_subscriber(c)}/sim-swap",
        "json": _sim_swap(),
    },
    "POST /telecom/cdr/rate": lambda c: {
        "path": "/telecom/cdr/rate",
        "json": {
            "cdr": CDRFactory.build_voice_cdr(next(_seq), msisdn=_subscriber(c), duration_seconds=60).model_dump(
                mode="json"
            )
        },
    },
}


def _probe_request(route) -> Request:
    """A request that cannot change state: placeholder ids, wrong-typed body."""
    path = re.sub(r"\{(\w+)(:\w+)?\}", "1", route.path)
    request: Request = {"path": path}
    if path == "/qa/test-history":
        request["params"] = {"test_id": "pytest::tests.api.test_flights::test_list_flights", "limit": 10}
    if route.dependant.body_params:
        request["json"] = []
    return request


# --------------------------------------------------------------------------
# Fixtures and helpers
# --------------------------------------------------------------------------


@pytest.fixture
def runtime_mode(monkeypatch):
    def _set(mode: str) -> None:
        monkeypatch.delenv("VERCEL_ENV", raising=False)
        monkeypatch.setattr(settings, "environment", "production" if mode == "edge" else "development")
        ProductionSafetyMiddleware.reset_rate_limits()

    # Authorization, not throttling, is under test: a 429 would hide the result.
    monkeypatch.setattr(ProductionSafetyMiddleware, "MAX_REQUESTS_PER_WINDOW", 10**9)
    yield _set
    ProductionSafetyMiddleware.reset_rate_limits()


RESET_CALLS: list[str] = []


@pytest.fixture
def no_shared_state_resets(monkeypatch):
    """The reset route runs its handler without a body; keep shared state intact."""
    RESET_CALLS.clear()
    monkeypatch.setattr(telecom_router, "reset_telecom_store", lambda: RESET_CALLS.append("telecom"))
    yield RESET_CALLS


@pytest.fixture
def anonymous_client(client):
    """The shared client with no leftover default Authorization header."""
    saved = client.headers.pop("Authorization", None)
    try:
        yield client
    finally:
        if saved is not None:
            client.headers["Authorization"] = saved


def _headers(identity: str) -> dict[str, str]:
    if identity == ANONYMOUS:
        return {}
    if identity == OTHER_PASSENGER:
        return auth_headers_for_user(OTHER_PASSENGER_USER)
    return auth_headers(ROLE_EMAILS[identity])


def _denied(mode: str, rule: Rule, response) -> bool:
    if response.status_code in (401, 403):
        return True
    if response.status_code != 404:
        return False
    if mode == "app" and rule.kind == OWNER:
        return True
    try:
        return mode == "edge" and response.json() == {"detail": "Not found"}
    except ValueError:
        return False


# --------------------------------------------------------------------------
# Tests
# --------------------------------------------------------------------------


def test_every_app_route_has_a_policy_row():
    missing = sorted(set(OPERATIONS) - set(POLICY))
    stale = sorted(set(POLICY) - set(OPERATIONS))
    assert not missing, (
        f"Routes without an authorization policy row in tests/security/authz_matrix_policy.py: {missing}"
    )
    assert not stale, f"Policy rows for routes the app no longer serves: {stale}"


def test_policy_table_matches_security_inventory():
    documented = inventory_classes()
    assert documented, "could not parse the endpoint table in the security inventory"
    mismatched = {
        key: (rule.inventory_class, documented.get(key))
        for key, rule in POLICY.items()
        if documented.get(key) != rule.inventory_class
    }
    assert not mismatched, f"policy row vs inventory classification: {mismatched}"
    assert not sorted(set(documented) - set(POLICY)), "inventory rows missing from the policy table"


def test_owned_record_rows_have_a_request_builder():
    owner_rows = {key for key, rule in POLICY.items() if rule.kind == OWNER}
    assert owner_rows == set(OWNED_RECORD_REQUESTS)


def test_known_gaps_point_at_real_denials():
    for (mode, key, identity), gap in KNOWN_GAPS.items():
        assert gap in GAP_REASONS, f"unknown gap ID {gap}"
        assert key in POLICY and identity in identities(mode, POLICY[key]), (mode, key, identity)
        assert not expected_allowed(mode, POLICY[key], identity), (
            f"{mode} {key} {identity}: a known gap must be a case the policy denies"
        )


def test_known_gaps_count_is_pinned():
    """Gaps may only shrink: the KNOWN_GAPS size per roadmap item is pinned."""
    counts: dict[str, int] = {}
    for gap in KNOWN_GAPS.values():
        counts[gap] = counts.get(gap, 0) + 1
    # A roadmap item pinned at 0 is fully fixed and has no entries.
    expected = {gap: n for gap, n in EXPECTED_KNOWN_GAP_COUNTS.items() if n}
    assert counts == expected, (
        f"KNOWN_GAPS per roadmap item is {counts}, expected {EXPECTED_KNOWN_GAP_COUNTS}. "
        "Deleted fixed gaps? Lower EXPECTED_KNOWN_GAP_COUNTS. A new gap needs a roadmap "
        "item and review, not a silent entry."
    )
    assert len(KNOWN_GAPS) == sum(EXPECTED_KNOWN_GAP_COUNTS.values())
    assert len(list(_known_gap_cases())) == len(KNOWN_GAPS), "every known gap must run as a case"


def _call(client, runtime_mode, mode: str, route_key: str, identity: str):
    rule = POLICY[route_key]
    runtime_mode(mode)

    if mode == "app" and rule.kind == OWNER:
        request = OWNED_RECORD_REQUESTS[route_key](client)
    else:
        request = _probe_request(OPERATIONS[route_key])

    method = route_key.split(" ", 1)[0]
    response = client.request(
        method, request["path"], headers=_headers(identity), json=request.get("json"), params=request.get("params")
    )
    detail = f"{mode} {route_key} as {identity}: {response.status_code} {response.text[:200]}"
    return rule, response, detail


_KNOWN_GAP_CASES = list(_known_gap_cases())

# pytest reports an empty parametrize as skipped, and the release gate counts
# skips as not passed, so the known-gap test exists only while a gap is open.
if _KNOWN_GAP_CASES:

    @pytest.mark.parametrize("mode, route_key, identity", _KNOWN_GAP_CASES)
    def test_authz_known_gap(anonymous_client, runtime_mode, no_shared_state_resets, mode, route_key, identity):
        """Passes while the gap is open (caller NOT denied); fails once it is fixed."""
        rule, response, detail = _call(anonymous_client, runtime_mode, mode, route_key, identity)
        gap = KNOWN_GAPS[(mode, route_key, identity)]
        assert not expected_allowed(mode, rule, identity)
        assert not _denied(mode, rule, response), (
            f"{known_gap_id(mode, route_key, identity)} looks FIXED: the call is now denied - {detail}. "
            f"Delete ({mode!r}, {route_key!r}, {identity!r}) from KNOWN_GAPS in "
            "tests/security/authz_matrix_policy.py (roadmap " + gap + f": {GAP_REASONS[gap]}) and lower "
            "EXPECTED_KNOWN_GAP_COUNTS; test_authz_matrix will then assert the denial."
        )


@pytest.mark.parametrize("mode, route_key, identity", list(_cases()))
def test_authz_matrix(anonymous_client, runtime_mode, no_shared_state_resets, mode, route_key, identity, request):
    rule, response, detail = _call(anonymous_client, runtime_mode, mode, route_key, identity)
    should_allow = expected_allowed(mode, rule, identity)
    denied = _denied(mode, rule, response)
    record_authz_observation(
        request,
        mode=mode,
        route_key=route_key,
        identity=identity,
        response=response,
        expected_allowed=should_allow,
        denied=denied,
    )
    record_authz_comparison(request, actual=not denied, expected=should_allow)
    if should_allow:
        assert not denied, f"expected allowed, got denied - {detail}"
        record_authz_comparison(
            request, actual=response.status_code < 500 and response.status_code not in (405, 429), expected=True
        )
        assert response.status_code < 500 and response.status_code not in (405, 429), (
            f"allowed call did not reach a working handler - {detail}"
        )
        if mode == "app" and rule.kind == OWNER:
            record_authz_comparison(request, actual=200 <= response.status_code < 300, expected=True)
            assert 200 <= response.status_code < 300, f"owner/admin call did not succeed - {detail}"
    else:
        assert denied, f"expected denied, got allowed - {detail}"


@pytest.mark.parametrize(
    "path, stub",
    [("/telecom/reset", "telecom")],
)
def test_matrix_reset_probes_are_stubbed(anonymous_client, runtime_mode, no_shared_state_resets, path, stub):
    """The matrix calls the reset route; it must hit the no-op stub, not real state."""
    runtime_mode("app")
    marker = SubscriberFactory.build(_SEQ_BASE - 1, status=SubscriptionStatus.ACTIVE)
    telecom_router._SUBSCRIBER_STORE[marker.msisdn] = marker
    active_domain = qa_router.domain_registry.get_active_domain_id()
    try:
        response = anonymous_client.post(path, headers=auth_headers(ROLE_EMAILS["admin"]))
        assert 200 <= response.status_code < 300, response.text
        assert no_shared_state_resets == [stub]
        assert marker.msisdn in telecom_router._SUBSCRIBER_STORE
        assert qa_router.domain_registry.get_active_domain_id() == active_domain
    finally:
        telecom_router._SUBSCRIBER_STORE.pop(marker.msisdn, None)


# Roadmap P1-6: the routes that used to answer an anonymous caller off Vercel
# (no auth dependency, or get_current_domain_user's demo-user fallback).
P1_6_FIXED_ROUTES = (
    "GET /qa/production/incidents",
    "GET /qa/production/incidents/{incident_id}",
    "GET /qa/requirements/{requirement_id}",
    "GET /qa/requirements/{requirement_id}/test-plan",
    "GET /qa/runtime/metrics",
    "POST /ai/rag/knowledge",
    "POST /ai/rca/remediate",
    "POST /ai/security/audit",
    "POST /ai/security/scan-suite",
    "POST /ecommerce/products",
    "POST /fintech/transfers/swift",
    "POST /qa/orchestrator/run",
    "POST /qa/performance/stress-test",
    "POST /qa/production/incidents/{incident_id}/resolve",
    "POST /qa/production/observations",
    "POST /qa/requirements/analyze",
    "POST /qa/requirements/{requirement_id}/engineering-plan",
    "POST /qa/test-runner/execute",
    "POST /quality-gate/evaluate",
    "POST /telecom/reset",
    "GET /ecommerce/orders",
    "GET /ecommerce/orders/{order_id}",
    "GET /fintech/accounts",
    "GET /fintech/accounts/{account_id}",
    "GET /fintech/transactions/{account_id}",
    "GET /healthcare/appointments",
    "GET /healthcare/observations",
    "GET /healthcare/patients",
    "GET /healthcare/patients/{patient_id}",
    "GET /telecom/subscribers/{msisdn}",
    "GET /telecom/subscribers/{msisdn}/cdrs",
    "POST /ecommerce/checkout",
    "POST /ecommerce/refunds",
    "POST /fintech/accounts",
    "POST /fintech/transfers",
    "POST /healthcare/appointments",
    "POST /healthcare/observations",
    "POST /healthcare/patients",
    "POST /telecom/cdr/rate",
    "POST /telecom/subscribers",
    "POST /telecom/subscribers/{msisdn}/sim-swap",
    "POST /telecom/subscribers/{msisdn}/status",
    "PUT /ecommerce/orders/{order_id}/status",
)


def test_p1_6_routes_are_all_known():
    assert len(P1_6_FIXED_ROUTES) == len(set(P1_6_FIXED_ROUTES)) == 43
    assert set(P1_6_FIXED_ROUTES) <= set(POLICY) & set(OPERATIONS)


@pytest.mark.parametrize("route_key", P1_6_FIXED_ROUTES)
def test_p1_6_anonymous_gets_401_off_vercel(anonymous_client, runtime_mode, no_shared_state_resets, route_key):
    """Off Vercel the app itself answers 401 with the API's usual body, even
    when the caller sends forged X-User-Role / X-User-Id headers."""
    runtime_mode("app")
    method = route_key.split(" ", 1)[0]
    request = _probe_request(OPERATIONS[route_key])
    response = anonymous_client.request(
        method,
        request["path"],
        headers={"X-User-Role": "admin", "X-User-Id": "101"},
        json=request.get("json"),
    )
    assert response.status_code == 401, f"{route_key}: {response.status_code} {response.text[:200]}"
    assert response.json() == {"detail": "Missing Authorization Bearer token"}
    assert response.headers.get("WWW-Authenticate") == "Bearer"
