"""Telecom charging, status changes and SIM swaps when two app instances share one PostgreSQL.

Each app process has its own thread lock, so between processes only the
subscriber's row lock keeps a balance, a status or a SIM consistent.
Business rules pinned here:
- two processes rating usage on one line lose no charge: the balance at the end
  is the balance at the start minus every stored charge;
- a charge waits for another instance's open change and starts from its result;
- a status change is judged against the committed status, not an older one;
- a completed SIM swap is the SIM the database holds.

The tests need PostgreSQL row locks. On any other database they are not
defined (never skipped); a guard test makes sure CI defines them.
"""

import json
import os
import secrets
import subprocess
import sys
import threading
import time
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, func, select, text

from app.db.database import SessionLocal, engine
from app.main import app
from app.models.telecom import TelecomCDRModel, TelecomSubscriberModel
from app.routers.telecom import reset_telecom_store
from domains.telecom.factories import CDRFactory, SubscriberFactory
from domains.telecom.models import SubscriptionStatus
from tests.conftest import auth_headers

RECORDS_PER_PROCESS = 40

# One app instance: says READY, waits for a line on stdin, then rates its records one after another.
INSTANCE = """
import json, sys
from fastapi.testclient import TestClient
from app.core.auth import DEMO_USERS, User, create_access_token
from app.main import app

records = json.loads(sys.argv[1])
owner = DEMO_USERS["passenger@qahub.io"]
token = create_access_token(User(**{key: owner[key] for key in ("id", "email", "name", "role")}))
client = TestClient(app, headers={"Authorization": f"Bearer {token}"})
print("READY", flush=True)
sys.stdin.readline()
print("CODES " + json.dumps([client.post("/telecom/cdr/rate", json={"cdr": r}).status_code for r in records]), flush=True)
"""


def test_telecom_race_tests_are_defined_on_ci_postgres():
    on_postgres = engine.dialect.name == "postgresql"
    defined = "test_two_processes_rating_one_line_lose_no_charge" in globals()
    assert defined == on_postgres
    if os.environ.get("CI") == "true" and os.environ.get("DATABASE_URL", "").startswith("postgresql"):
        assert defined, "CI runs on PostgreSQL but the telecom race tests are not defined"


if engine.dialect.name == "postgresql":

    @pytest.fixture()
    def api():
        reset_telecom_store()
        yield TestClient(app, headers=auth_headers())
        reset_telecom_store()

    @pytest.fixture()
    def line(api):
        """A new active line with a balance of 1000 on a plan that bills every voice minute; removed afterwards."""
        index = 100_000 + secrets.randbelow(900_000)
        sub = SubscriberFactory.build(index, plan_id="PLAN-IOT-FLEET", status=SubscriptionStatus.ACTIVE, balance=1000.0)
        created = api.post("/telecom/subscribers", json=sub.model_dump(mode="json"))
        assert created.status_code == 201, created.text
        yield sub
        with SessionLocal() as db:
            db.execute(delete(TelecomCDRModel).where(TelecomCDRModel.msisdn == sub.msisdn))
            db.execute(delete(TelecomSubscriberModel).where(TelecomSubscriberModel.msisdn == sub.msisdn))
            db.commit()

    def _record(msisdn: str, duration_seconds: int) -> dict:
        cdr = CDRFactory.build_voice_cdr(0, msisdn=msisdn, duration_seconds=duration_seconds)
        return {**cdr.model_dump(mode="json"), "cdr_id": f"CDR-RACE-{secrets.token_hex(8)}"}

    def _stored(msisdn: str) -> TelecomSubscriberModel:
        with SessionLocal() as db:
            return db.execute(
                select(TelecomSubscriberModel).where(TelecomSubscriberModel.msisdn == msisdn)
            ).scalar_one()

    def _wait_until_blocked_by(holder_pid: int, thread: threading.Thread) -> bool:
        """True once a session waits for a lock of ``holder_pid``; False if the thread ended first."""
        deadline = time.monotonic() + 30
        with SessionLocal() as db:
            while time.monotonic() < deadline:
                waiting = db.execute(
                    text("SELECT count(*) FROM pg_stat_activity WHERE :pid = ANY(pg_blocking_pids(pid))"),
                    {"pid": holder_pid},
                ).scalar_one()
                db.rollback()
                if waiting:
                    return True
                thread.join(timeout=0.01)
                if not thread.is_alive():
                    return False
        raise AssertionError("the request neither finished nor waited for the lock in 30 seconds")

    def _while_another_instance_changes(msisdn: str, values: dict, request):
        """Runs ``request`` while another session holds an uncommitted change of the line, then commits it.

        Returns the response and whether the request waited for the other session.
        """
        responses: list = []
        with SessionLocal() as other:
            holder_pid = other.execute(text("SELECT pg_backend_pid()")).scalar_one()
            row = other.execute(
                select(TelecomSubscriberModel).where(TelecomSubscriberModel.msisdn == msisdn)
            ).scalar_one()
            for column, value in values.items():
                setattr(row, column, value)
            other.flush()  # the row is now locked by this session
            thread = threading.Thread(target=lambda: responses.append(request()))
            thread.start()
            try:
                waited = _wait_until_blocked_by(holder_pid, thread)
                other.commit()
            finally:
                other.rollback()
                thread.join(timeout=30)
        return responses[0], waited

    def test_two_processes_rating_one_line_lose_no_charge(line):
        # Distinct durations, so no record repeats another one's usage.
        workloads = [
            [_record(line.msisdn, 60 * n + process) for n in range(1, RECORDS_PER_PROCESS + 1)] for process in (0, 1)
        ]
        env = {**os.environ, "PYTHONPATH": os.pathsep.join(p for p in sys.path if p)}
        instances = [
            subprocess.Popen(
                [sys.executable, "-c", INSTANCE, json.dumps(records)],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                env=env,
            )
            for records in workloads
        ]
        try:
            for instance in instances:
                assert any(output.strip() == "READY" for output in instance.stdout), "an app instance did not start"
            for instance in instances:
                instance.stdin.write("go\n")
                instance.stdin.flush()
            outputs = [instance.communicate(timeout=120)[0] for instance in instances]
        finally:
            for instance in instances:
                instance.kill()
                instance.wait(timeout=30)

        for output in outputs:
            codes = next(entry for entry in output.splitlines() if entry.startswith("CODES "))
            assert json.loads(codes.removeprefix("CODES ")) == [200] * RECORDS_PER_PROCESS
        with SessionLocal() as db:
            count, charged = db.execute(
                select(func.count(), func.sum(TelecomCDRModel.rated_amount)).where(
                    TelecomCDRModel.msisdn == line.msisdn
                )
            ).one()
        assert count == 2 * RECORDS_PER_PROCESS
        assert charged > 0
        stored = _stored(line.msisdn)
        assert stored.balance == Decimal("1000.00") - charged
        assert stored.minutes_used == 2 * sum(range(1, RECORDS_PER_PROCESS + 1))

    def test_a_charge_waits_for_another_instance_and_starts_from_its_balance(api, line):
        response, waited = _while_another_instance_changes(
            line.msisdn,
            {"balance": Decimal("900.00")},
            lambda: api.post("/telecom/cdr/rate", json={"cdr": _record(line.msisdn, 600)}),
        )

        assert waited
        assert response.status_code == 200, response.text
        assert response.json()["rated_amount"] == 2.5  # 10 minutes at 0.25
        assert response.json()["balance_remaining"] == 897.5
        assert _stored(line.msisdn).balance == Decimal("897.50")

    def test_a_status_change_is_judged_against_the_committed_status(api, line):
        response, waited = _while_another_instance_changes(
            line.msisdn,
            {"status": "cancelled"},
            lambda: api.post(f"/telecom/subscribers/{line.msisdn}/status", json={"target_status": "suspended"}),
        )

        assert waited
        assert response.status_code == 422, response.text
        assert "from 'cancelled' to 'suspended'" in response.json()["detail"][0]["msg"]
        assert _stored(line.msisdn).status == "cancelled"

    def test_a_completed_sim_swap_is_the_sim_the_database_holds(api, line):
        """The caller asks for the SIM the line has now, while another instance is changing it."""
        response, waited = _while_another_instance_changes(
            line.msisdn,
            {"iccid": f"89310{secrets.randbelow(10**14):014d}", "imsi": f"31026{secrets.randbelow(10**10):010d}"},
            lambda: api.post(
                f"/telecom/subscribers/{line.msisdn}/sim-swap",
                json={"new_iccid": line.sim.iccid, "new_imsi": line.sim.imsi},
            ),
        )

        assert response.status_code == 200, response.text
        assert response.json()["status"] == "SWAP_COMPLETED"
        stored = _stored(line.msisdn)
        assert (stored.iccid, stored.imsi) == (line.sim.iccid, line.sim.imsi)
        assert waited
