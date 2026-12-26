"""HTTP tests for POST /telecom/reset, the telecom 404 paths (gap review S7),
ownership on every route (roadmap P1-2), fail-closed storage (P1-1), defect IDs
that match the registry (P2-1) and paged CDR history (gap review M3).

Business rules pinned here:
- reset clears this instance's in-memory subscriber cache; PostgreSQL is the
  source of truth (roadmap P1-3), so a stored line still answers afterwards;
- reset is idempotent and only accepts POST;
- in production the reset is denied (403) and the store is left untouched;
- status changes and SIM swaps on an unknown MSISDN answer 404, and invalid
  target states answer 422;
- a caller who neither owns a line nor is admin gets 404 on every read and
  write of it, and cannot re-provision its MSISDN (409);
- a database error answers 503 and leaves the hermetic store unchanged;
- only exact registry IDs inject a defect, each the one the registry documents;
- CDR history is paged: limit 1..200 (default 50), offset >= 0.
"""

import secrets
from contextlib import contextmanager

import pytest
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app.core.auth import User
from app.core.config import settings
from app.core.production_safety import ProductionSafetyMiddleware
from app.routers import telecom as telecom_router
from app.routers.telecom import reset_telecom_store, resolve_defect
from domains.telecom.defects import TELECOM_DEFECT_REGISTRY, TelecomDefectType
from domains.telecom.factories import CDRFactory, SIMFactory, SubscriberFactory
from domains.telecom.models import SubscriptionStatus
from tests.conftest import auth_headers, auth_headers_for_user, authenticated

# Lines, SIM cards and usage records stay in the database, so each run takes new
# indexes. A multiple of 3: the plans repeat every 3 indexes, so each test keeps its plan.
RUN = 3 * (secrets.randbelow(32_000_000) + 1_000_000)
RESET_BODY = {"status": "RESET", "message": "Telecom in-memory stores cleared"}
PROD_DENIED = "This operation is disabled in the public production demo."
UNKNOWN_MSISDN = "+19995550000"
# POST /telecom/reset is QA-staff only (roadmap P1-6); admin always passes.
RESET_STAFF = auth_headers("qa@qahub.io")


@pytest.fixture(autouse=True)
def _passenger_session(client):
    """Telecom routes need a bearer token off Vercel (roadmap P1-6); act as the
    passenger demo user, who used to be the anonymous fallback identity."""
    with authenticated(client):
        yield


@pytest.fixture(autouse=True)
def clean_telecom_store():
    reset_telecom_store()
    yield
    reset_telecom_store()


def _provision(client, index: int) -> str:
    sub = SubscriberFactory.build(RUN + index, status=SubscriptionStatus.ACTIVE)
    created = client.post("/telecom/subscribers", json=sub.model_dump(mode="json"))
    assert created.status_code == 201
    return sub.msisdn


def _new_sim(index: int) -> dict:
    """The body of a SIM swap to a card that no line of an earlier run holds."""
    sim = SIMFactory.build(RUN + index)
    return {"new_iccid": sim.iccid, "new_imsi": sim.imsi}


def _suspend(client, msisdn: str):
    return client.post(f"/telecom/subscribers/{msisdn}/status", json={"target_status": "suspended"})


def test_reset_returns_documented_body(client):
    response = client.post("/telecom/reset", headers=RESET_STAFF)

    assert response.status_code == 200
    assert response.json() == RESET_BODY


def test_reset_clears_the_cache_but_postgres_keeps_the_line(client):
    """PostgreSQL is the source of truth (roadmap P1-3): the reset empties this
    instance's in-memory cache, and the stored line is read back from the database."""
    msisdn = _provision(client, 7101)
    assert _suspend(client, msisdn).status_code == 200

    assert client.post("/telecom/reset", headers=RESET_STAFF).status_code == 200
    assert telecom_router._SUBSCRIBER_STORE == {}

    after = client.post(f"/telecom/subscribers/{msisdn}/status", json={"target_status": "active"})
    assert after.status_code == 200, after.text
    assert after.json()["status"] == "active"


def test_reset_is_idempotent(client):
    first = client.post("/telecom/reset", headers=RESET_STAFF)
    second = client.post("/telecom/reset", headers=RESET_STAFF)

    assert first.status_code == second.status_code == 200
    assert first.json() == second.json() == RESET_BODY


@pytest.mark.parametrize(
    "headers, status",
    [
        pytest.param({"Authorization": ""}, 401, id="anonymous"),
        pytest.param(auth_headers("passenger@qahub.io"), 403, id="passenger"),
        pytest.param(auth_headers("release@qahub.io"), 403, id="release_manager"),
    ],
)
def test_reset_needs_qa_staff_and_keeps_the_store_when_denied(client, headers, status):
    msisdn = _provision(client, 7104)

    denied = client.post("/telecom/reset", headers=headers)

    assert denied.status_code == status, denied.text
    assert _suspend(client, msisdn).status_code == 200


def test_reset_rejects_get(client):
    assert client.get("/telecom/reset").status_code == 405


def test_reset_is_denied_in_production_and_keeps_the_store(client, monkeypatch):
    msisdn = _provision(client, 7102)

    monkeypatch.setattr(settings, "environment", "production")
    ProductionSafetyMiddleware.reset_rate_limits()
    try:
        denied = client.post("/telecom/reset", headers=RESET_STAFF)
    finally:
        monkeypatch.setattr(settings, "environment", "development")
        ProductionSafetyMiddleware.reset_rate_limits()

    assert denied.status_code == 403
    assert denied.json()["detail"] == PROD_DENIED
    # The denied reset must not have cleared the line.
    assert _suspend(client, msisdn).status_code == 200


def test_status_change_for_unknown_subscriber_is_404(client):
    response = client.post(f"/telecom/subscribers/{UNKNOWN_MSISDN}/status", json={"target_status": "active"})

    assert response.status_code == 404
    assert response.json()["detail"] == f"Subscriber {UNKNOWN_MSISDN} not found"


def test_status_change_with_unknown_target_state_is_422(client):
    msisdn = _provision(client, 7103)

    response = client.post(f"/telecom/subscribers/{msisdn}/status", json={"target_status": "PAUSED"})

    assert response.status_code == 422
    assert ["body", "target_status"] in [error["loc"] for error in response.json()["detail"]]


def test_sim_swap_for_unknown_subscriber_is_404(client):
    response = client.post(
        f"/telecom/subscribers/{UNKNOWN_MSISDN}/sim-swap",
        json={"new_iccid": "8931099999999999999", "new_imsi": "310260999999999"},
    )

    assert response.status_code == 404
    assert response.json()["detail"] == f"Subscriber {UNKNOWN_MSISDN} not found"


# ---------------------------------------------------------------------------
# Ownership, fail-closed storage, defect IDs and CDR paging
# (roadmap P1-1, P1-2, P2-1; gap review M3)
# ---------------------------------------------------------------------------
OWNER = auth_headers("passenger@qahub.io")
QA = auth_headers("qa@qahub.io")
ADMIN = auth_headers("admin@qahub.io")
OTHER = auth_headers_for_user(
    User(id=9301, email="telecom.other@example.test", name="Other Subscriber", role="passenger")
)
NON_OWNERS = [pytest.param(OTHER, id="other_passenger"), pytest.param(QA, id="qa_engineer")]


def _line(client, index: int, headers=OWNER, **overrides) -> str:
    sub = SubscriberFactory.build(RUN + index, status=SubscriptionStatus.ACTIVE, **overrides)
    created = client.post("/telecom/subscribers", headers=headers, json=sub.model_dump(mode="json"))
    assert created.status_code == 201, created.text
    return sub.msisdn


def _rate(client, cdr, headers=OWNER, defect=None):
    extra = {"X-Simulate-Defect": defect} if defect else {}
    return client.post("/telecom/cdr/rate", headers={**headers, **extra}, json={"cdr": cdr.model_dump(mode="json")})


@contextmanager
def _database_down(monkeypatch, method: str):
    def _fail(*_args, **_kwargs):
        raise OperationalError("SELECT 1", {}, Exception("database is down"))

    with monkeypatch.context() as patch:
        patch.setattr(Session, method, _fail)
        yield


@pytest.mark.parametrize("caller", NON_OWNERS)
def test_non_owner_cannot_sim_swap_another_users_line(client, caller):
    msisdn = _line(client, 7201)
    before = telecom_router._SUBSCRIBER_STORE[msisdn].sim.iccid

    response = client.post(
        f"/telecom/subscribers/{msisdn}/sim-swap",
        headers=caller,
        json={"new_iccid": "8931072010000000001", "new_imsi": "310260720100001"},
    )

    assert response.status_code == 404
    assert response.json()["detail"] == f"Subscriber {msisdn} not found"
    assert telecom_router._SUBSCRIBER_STORE[msisdn].sim.iccid == before


@pytest.mark.parametrize("caller", NON_OWNERS)
def test_non_owner_cannot_change_status_of_another_users_line(client, caller):
    msisdn = _line(client, 7202)

    response = client.post(f"/telecom/subscribers/{msisdn}/status", headers=caller, json={"target_status": "suspended"})

    assert response.status_code == 404
    assert telecom_router._SUBSCRIBER_STORE[msisdn].status == SubscriptionStatus.ACTIVE


@pytest.mark.parametrize("caller", NON_OWNERS)
def test_non_owner_cannot_rate_usage_on_another_users_line(client, caller):
    msisdn = _line(client, 7203)
    balance = telecom_router._SUBSCRIBER_STORE[msisdn].balance

    response = _rate(client, CDRFactory.build_voice_cdr(RUN + 7203, msisdn=msisdn, duration_seconds=60), caller)

    assert response.status_code == 404
    assert telecom_router._SUBSCRIBER_STORE[msisdn].balance == balance


@pytest.mark.parametrize("caller", NON_OWNERS)
def test_non_owner_reads_of_another_users_line_answer_404(client, caller):
    msisdn = _line(client, 7204)

    assert client.get(f"/telecom/subscribers/{msisdn}", headers=caller).status_code == 404
    assert client.get(f"/telecom/subscribers/{msisdn}/cdrs", headers=caller).status_code == 404


def test_admin_can_act_on_any_line(client):
    msisdn = _line(client, 7205)

    assert client.get(f"/telecom/subscribers/{msisdn}", headers=ADMIN).status_code == 200
    swap = client.post(
        f"/telecom/subscribers/{msisdn}/sim-swap",
        headers=ADMIN,
        json=_new_sim(720500),
    )
    assert swap.status_code == 200
    assert swap.json()["status"] == "SWAP_COMPLETED"


def test_provisioning_another_users_msisdn_is_refused_and_keeps_their_line(client):
    msisdn = _line(client, 7206)
    hijack = SubscriberFactory.build(RUN + 7206, status=SubscriptionStatus.SUSPENDED)

    response = client.post("/telecom/subscribers", headers=OTHER, json=hijack.model_dump(mode="json"))

    assert response.status_code == 409
    assert telecom_router._SUBSCRIBER_STORE[msisdn].status == SubscriptionStatus.ACTIVE
    owner_view = client.get(f"/telecom/subscribers/{msisdn}", headers=OWNER)
    assert owner_view.status_code == 200
    assert owner_view.json()["status"] == "active"


def test_unknown_subscriber_profile_is_404_not_a_fabricated_line(client):
    response = client.get(f"/telecom/subscribers/{UNKNOWN_MSISDN}", headers=ADMIN)

    assert response.status_code == 404
    assert UNKNOWN_MSISDN not in telecom_router._SUBSCRIBER_STORE


def test_rating_usage_for_unknown_subscriber_is_404_not_a_new_line(client):
    response = _rate(client, CDRFactory.build_voice_cdr(RUN + 7207, msisdn=UNKNOWN_MSISDN, duration_seconds=60))

    assert response.status_code == 404
    assert UNKNOWN_MSISDN not in telecom_router._SUBSCRIBER_STORE


def test_provisioning_when_the_database_fails_is_503_and_stores_nothing(client, monkeypatch):
    sub = SubscriberFactory.build(RUN + 7208, status=SubscriptionStatus.ACTIVE)

    with _database_down(monkeypatch, "commit"):
        response = client.post("/telecom/subscribers", headers=OWNER, json=sub.model_dump(mode="json"))

    assert response.status_code == 503
    assert sub.msisdn not in telecom_router._SUBSCRIBER_STORE


def test_status_change_when_the_database_fails_is_503_and_changes_nothing(client, monkeypatch):
    msisdn = _line(client, 7209)

    with _database_down(monkeypatch, "commit"):
        response = _suspend(client, msisdn)

    assert response.status_code == 503
    assert telecom_router._SUBSCRIBER_STORE[msisdn].status == SubscriptionStatus.ACTIVE


def test_cdr_history_when_the_database_fails_is_503_not_another_store(client, monkeypatch):
    msisdn = _line(client, 7210)
    assert _rate(client, CDRFactory.build_voice_cdr(RUN + 7210, msisdn=msisdn, duration_seconds=60)).status_code == 200

    with _database_down(monkeypatch, "query"):
        response = client.get(f"/telecom/subscribers/{msisdn}/cdrs", headers=OWNER)

    assert response.status_code == 503


def test_cdr_history_of_a_line_with_no_usage_is_empty(client):
    msisdn = _line(client, 7211)

    response = client.get(f"/telecom/subscribers/{msisdn}/cdrs", headers=OWNER)

    assert response.status_code == 200
    assert response.json() == []


def test_cdr_history_is_paged(client):
    msisdn = _line(client, 7212, balance=500.0)
    for n in range(3):
        cdr = CDRFactory.build_voice_cdr(RUN + 721200 + n, msisdn=msisdn, duration_seconds=60 + n)
        assert _rate(client, cdr).status_code == 200

    everything = client.get(f"/telecom/subscribers/{msisdn}/cdrs", headers=OWNER).json()
    page = client.get(f"/telecom/subscribers/{msisdn}/cdrs?limit=2&offset=1", headers=OWNER)

    assert len(everything) == 3
    assert page.status_code == 200
    assert [c["cdr_id"] for c in page.json()] == [c["cdr_id"] for c in everything[1:3]]


@pytest.mark.parametrize("query", ["limit=0", "limit=201", "offset=-1"])
def test_cdr_history_rejects_out_of_range_paging(client, query):
    msisdn = _line(client, 7213)

    response = client.get(f"/telecom/subscribers/{msisdn}/cdrs?{query}", headers=OWNER)

    assert response.status_code == 422


def test_resolve_defect_accepts_registry_ids_only():
    for defect_id in TELECOM_DEFECT_REGISTRY:
        assert resolve_defect(defect_id) is TelecomDefectType(defect_id)
    for other in (None, "", "SIM_SWAP_RACE", "CDR_PII_UNMASKED_LOG", "def-tc-001", "DEF-TC-999"):
        assert resolve_defect(other) is None


def test_def_tc_001_is_the_sim_swap_race_not_a_cpni_leak(client):
    msisdn = _line(client, 7214)

    profile = client.get(f"/telecom/subscribers/{msisdn}", headers={**OWNER, "X-Simulate-Defect": "DEF-TC-001"})
    leak = client.get(f"/telecom/subscribers/{msisdn}", headers={**OWNER, "X-Simulate-Defect": "DEF-TC-006"})

    assert profile.status_code == 200
    assert "_diagnostic_trace" not in profile.json()
    assert leak.json()["_diagnostic_trace"]["cpni_violation_flag"] is True


def test_def_tc_002_is_the_overage_bug_not_a_sim_swap_race(client):
    msisdn = _line(client, 7215)

    swap = client.post(
        f"/telecom/subscribers/{msisdn}/sim-swap",
        headers={**OWNER, "X-Simulate-Defect": "DEF-TC-002"},
        json=_new_sim(721500),
    )

    assert swap.status_code == 200
    assert swap.json()["status"] == "SWAP_COMPLETED"
    assert swap.json()["twin_sim_active"] is False


def test_defect_enum_names_do_not_inject_defects(client):
    msisdn = _line(client, 7216)

    swap = client.post(
        f"/telecom/subscribers/{msisdn}/sim-swap",
        headers={**OWNER, "X-Simulate-Defect": "SIM_SWAP_RACE"},
        json=_new_sim(721600),
    )

    assert swap.json()["status"] == "SWAP_COMPLETED"
