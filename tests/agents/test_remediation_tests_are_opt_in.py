"""The stored patch check starts regression tests only for a caller that asks for them.

- POST /ai/rca and POST /qa/production/observations never start a test process,
  whatever the request text says and wherever the API was started.
- The tests use their own throwaway database, not the one of the API.
- One regression run at a time per process; a second request is told so.
"""

import subprocess
import threading
import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import remediation
from agents import DefectRCAAgent
from app.main import app
from tests.conftest import auth_headers

REPO_ROOT = Path(__file__).resolve().parents[2]
START_FOLDERS = [".", "backend"]
WORKFLOW_WORDS = ["fix", "prefix-service", "remediate", "DEF-001", "DEF-004"]

anonymous = TestClient(app)
qa_staff = TestClient(app, headers=auth_headers("qa@qahub.io"))


@pytest.fixture(autouse=True)
def local_env(monkeypatch):
    for name in ("VERCEL", "VERCEL_ENV", "QA_ENVIRONMENT"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def started_processes(monkeypatch):
    """Record and refuse every process start; subprocess.run and asyncio both go through Popen."""
    started = []

    def refuse(*args, **_kwargs):
        started.append(args)
        raise OSError("no process may start here")

    monkeypatch.setattr(subprocess, "Popen", refuse)
    return started


# --- Routes that must never start tests ---
@pytest.mark.parametrize("folder", START_FOLDERS)
@pytest.mark.parametrize("field", ["endpoint", "component"])
@pytest.mark.parametrize("text", WORKFLOW_WORDS)
def test_rca_route_starts_no_process(monkeypatch, started_processes, folder, field, text):
    monkeypatch.chdir(REPO_ROOT / folder)
    resp = anonymous.post("/ai/rca", json={"error_message": "x", field: text})
    assert started_processes == []
    assert resp.status_code == 200
    data = resp.json()
    assert "stored patch check: NOT_VERIFIED" in data["output"]
    assert "**Regression Passed**: `not run`" in data["output"]
    assert "**Quality Gate**: `not run`" in data["output"]
    assert "The patch was not applied. No tests ran." in data["output"]
    assert "Regression step: not run" in [event["description"] for event in data["events"]]


@pytest.mark.parametrize("folder", START_FOLDERS)
@pytest.mark.parametrize("text", WORKFLOW_WORDS)
def test_observation_route_starts_no_process(monkeypatch, started_processes, folder, text):
    monkeypatch.chdir(REPO_ROOT / folder)
    resp = qa_staff.post(
        "/qa/production/observations",
        json={
            "signal": f"synthetic-{uuid.uuid4().hex}",
            "status": "ERROR",
            "summary": f"Synthetic failure in {text}",
            "details": {"run_regression": True, "defect_id": "DEF-001"},
        },
    )
    assert started_processes == []
    assert resp.status_code == 200
    incident = qa_staff.get(f"/qa/production/incidents/{resp.json()['incident_id']}").json()
    assert "stored patch check: NOT_VERIFIED" in incident["root_cause"]
    assert "No tests ran." in incident["root_cause"]


# --- Off by default at every level ---
def test_workflow_and_assistant_start_no_process_by_default(started_processes):
    for result in (
        remediation.execute_remediation_workflow("DEF-001"),
        DefectRCAAgent().remediate("DEF-001"),
    ):
        assert result.status == "NOT_VERIFIED"
        assert result.tests_executed == 0
        assert result.resolution_details.endswith("No tests ran.")
    assert started_processes == []


@pytest.mark.anyio
@pytest.mark.parametrize("value", [None, False, "true", "false", 1])
async def test_only_an_explicit_true_turns_the_tests_on(started_processes, value):
    run = await DefectRCAAgent().execute(
        task="Remediate defect DEF-001", context={"remediate": True, "defect_id": "DEF-001", "run_regression": value}
    )
    assert started_processes == []
    assert "No tests ran." in run.output


# --- The tests use their own database ---
def _capture_pytest_environment(monkeypatch):
    seen = []
    real_run = subprocess.run

    def fake_pytest(command, **kwargs):
        if "pytest" not in command:
            return real_run(command, **kwargs)
        seen.append(kwargs["env"])
        return subprocess.CompletedProcess(command, 0, stdout="1 passed in 0.01s\n", stderr="")

    monkeypatch.setattr(subprocess, "run", fake_pytest)
    return seen


@pytest.mark.parametrize("url", ["sqlite:///./api.db", "postgresql+psycopg://localhost/api_database"])
def test_api_database_is_not_passed_to_the_tests(monkeypatch, url):
    monkeypatch.setenv("DATABASE_URL", url)
    monkeypatch.delenv("REQUIRE_POSTGRES", raising=False)
    monkeypatch.setenv("QA_MARKER", "kept")
    seen = _capture_pytest_environment(monkeypatch)
    remediation.execute_in_process_regression(["tests/unit/test_openapi_diff.py"])
    assert len(seen) == 1
    assert "DATABASE_URL" not in seen[0]
    assert seen[0]["QA_MARKER"] == "kept"


def test_declared_postgres_test_database_is_kept(monkeypatch):
    """CI sets REQUIRE_POSTGRES=1: the nested tests stay on that PostgreSQL test database."""
    url = "postgresql+psycopg://localhost/ci_test_database"
    monkeypatch.setenv("DATABASE_URL", url)
    monkeypatch.setenv("REQUIRE_POSTGRES", "1")
    seen = _capture_pytest_environment(monkeypatch)
    remediation.execute_in_process_regression(["tests/unit/test_openapi_diff.py"])
    assert [env["DATABASE_URL"] for env in seen] == [url]


def test_relative_sqlite_address_of_the_api_does_not_fail_the_tests(monkeypatch):
    """AGENTS.md starts the API from backend/ with a relative SQLite address."""
    name = f"api-{uuid.uuid4().hex}.db"
    stray = REPO_ROOT / name
    monkeypatch.chdir(REPO_ROOT / "backend")
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///./{name}")
    monkeypatch.delenv("REQUIRE_POSTGRES", raising=False)
    try:
        is_green, passed, failed, skipped, errors = remediation.execute_in_process_regression(
            ["tests/api/test_bookings.py"]
        )
        assert (is_green, failed, skipped, errors) == (True, 0, 0, [])
        assert passed > 0
        assert not stray.exists()
    finally:
        stray.unlink(missing_ok=True)


# --- One run at a time ---
def test_second_request_is_told_that_a_run_is_in_progress(monkeypatch):
    running, finish = threading.Event(), threading.Event()
    calls = []

    def slow_run(test_files):
        calls.append(test_files)
        running.set()
        assert finish.wait(30)
        return True, 1, 0, 0, []

    monkeypatch.setattr(remediation, "execute_in_process_regression", slow_run)
    answers = []
    first = threading.Thread(
        target=lambda: answers.append(qa_staff.post("/ai/rca/remediate", json={"defect_id": "DEF-001"}))
    )
    first.start()
    try:
        assert running.wait(30)
        # Release the first run late, so a second run that wrongly starts cannot hang this test.
        timer = threading.Timer(5, finish.set)
        timer.start()
        second = qa_staff.post("/ai/rca/remediate", json={"defect_id": "DEF-003"})
        timer.cancel()
    finally:
        finish.set()
        first.join(30)

    assert len(calls) == 1
    assert second.status_code == 200
    data = second.json()
    assert data["status"] == "NOT_VERIFIED"
    assert data["defect_resolved"] is data["regression_passed"] is data["quality_gate_passed"] is False
    assert data["tests_executed"] == data["tests_passed"] == data["tests_failed"] == 0
    assert remediation.REGRESSION_BUSY_MESSAGE in data["violations"]
    assert remediation.REGRESSION_BUSY_MESSAGE in data["resolution_details"]
    assert answers[0].json()["tests_executed"] == 1


def test_a_broken_run_does_not_block_the_next_one(monkeypatch):
    def broken(_files):
        raise RuntimeError("runner broke")

    monkeypatch.setattr(remediation, "execute_in_process_regression", broken)
    with pytest.raises(RuntimeError):
        remediation.execute_remediation_workflow("DEF-001", run_regression=True)
    monkeypatch.setattr(remediation, "execute_in_process_regression", lambda _files: (True, 1, 0, 0, []))
    assert remediation.execute_remediation_workflow("DEF-001", run_regression=True).tests_executed == 1
