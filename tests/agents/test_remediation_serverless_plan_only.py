"""POST /ai/rca/remediate never runs pytest inside a serverless request (roadmap P2-12).

On Vercel (VERCEL or VERCEL_ENV set) the route answers 200 with the usual
typed AiRemediationResponse in a plan-only form: status PLAN_ONLY, nothing
executed, and the pytest command to run elsewhere. Local/dev keeps running the
impacted regression (covered by test_defect_rca_auto_remediation.py).

On a Vercel preview or production deploy the production edge middleware already
answers 403 before the route runs; the route-level guard is what protects
`vercel dev` (VERCEL_ENV=development) and any deploy without that middleware.
"""

import subprocess

import pytest
from fastapi.testclient import TestClient

import remediation
from app.main import app
from tests.conftest import auth_headers

client = TestClient(app, headers=auth_headers("qa@qahub.io"))
PLAN_ONLY_KEYS = {
    "defect_id",
    "defect_name",
    "status",
    "diagnosis",
    "severity",
    "defect_resolved",
    "regression_passed",
    "quality_gate_passed",
    "patch",
    "regression_plan",
    "tests_executed",
    "tests_passed",
    "tests_failed",
    "resolution_details",
    "execution_time_ms",
    "violations",
}


@pytest.fixture
def no_subprocess(monkeypatch):
    def refuse(*args, **kwargs):
        pytest.fail("remediation must not spawn a pytest subprocess on serverless")

    monkeypatch.setattr(subprocess, "run", refuse)
    monkeypatch.setattr(subprocess, "Popen", refuse)


@pytest.fixture
def local_env(monkeypatch):
    for name in ("VERCEL", "VERCEL_ENV"):
        monkeypatch.delenv(name, raising=False)


@pytest.mark.parametrize(
    "env",
    [{"VERCEL": "1"}, {"VERCEL_ENV": "preview"}, {"VERCEL": "1", "VERCEL_ENV": "development"}],
)
def test_serverless_runtime_is_detected(monkeypatch, local_env, env):
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    assert remediation.is_serverless_runtime() is True


def test_local_runtime_is_not_serverless(local_env, monkeypatch):
    monkeypatch.setenv("VERCEL", "  ")
    assert remediation.is_serverless_runtime() is False


@pytest.mark.parametrize("defect_id", ["DEF-001", "DEF-002", "DEF-005"])
def test_remediate_on_vercel_returns_typed_plan_only_response(monkeypatch, local_env, no_subprocess, defect_id):
    monkeypatch.setenv("VERCEL", "1")
    monkeypatch.setenv("VERCEL_ENV", "development")
    resp = client.post("/ai/rca/remediate", json={"defect_id": defect_id, "run_regression": True})
    assert resp.status_code == 200
    data = resp.json()
    assert set(data) == PLAN_ONLY_KEYS
    assert data["status"] == "PLAN_ONLY"
    assert data["defect_id"] == defect_id
    assert data["tests_executed"] == data["tests_passed"] == data["tests_failed"] == 0
    assert data["regression_passed"] is False
    assert data["quality_gate_passed"] is False
    assert data["violations"] == []
    assert "not run inside a request on serverless" in data["resolution_details"]
    assert data["regression_plan"]["pytest_command"] in data["resolution_details"]
    assert data["patch"]["target_file"]


def test_workflow_is_plan_only_on_serverless_even_without_route(monkeypatch, local_env, no_subprocess):
    monkeypatch.setenv("VERCEL", "1")
    result = remediation.execute_remediation_workflow("DEF-001", run_regression=True)
    assert result.status == "PLAN_ONLY"
    assert result.tests_executed == 0
    assert result.quality_gate_result is None


def test_regression_runner_refuses_on_serverless_without_spawning(monkeypatch, local_env, no_subprocess):
    monkeypatch.setenv("QA_ENVIRONMENT", "test")
    monkeypatch.setenv("VERCEL", "1")
    monkeypatch.setenv("VERCEL_ENV", "preview")
    passed, p_count, f_count, s_count, errors = remediation.execute_in_process_regression(
        ["tests/test_governance_controls.py"]
    )
    assert (passed, p_count, f_count, s_count) == (False, 0, 1, 0)
    assert "serverless" in errors[0]


def test_run_regression_false_on_serverless_is_also_plan_only(monkeypatch, local_env, no_subprocess):
    monkeypatch.setenv("VERCEL", "1")
    monkeypatch.setenv("VERCEL_ENV", "development")
    resp = client.post("/ai/rca/remediate", json={"defect_id": "DEF-003", "run_regression": False})
    assert resp.status_code == 200
    assert resp.json()["status"] == "PLAN_ONLY"
    assert resp.json()["tests_executed"] == 0


def test_local_run_regression_false_reports_nothing_verified(local_env, no_subprocess):
    """Off Vercel, run_regression=false runs nothing, so it verifies nothing and counts nothing."""
    resp = client.post("/ai/rca/remediate", json={"defect_id": "DEF-001", "run_regression": False})
    assert resp.status_code == 200
    data = resp.json()
    assert set(data) == PLAN_ONLY_KEYS
    assert data["status"] == "NOT_VERIFIED"
    assert data["tests_executed"] == data["tests_passed"] == data["tests_failed"] == 0
    assert data["regression_passed"] is False
    assert data["quality_gate_passed"] is False
    assert data["resolution_details"].startswith("Template patch check:")


@pytest.mark.parametrize("defect_id", ["DEF-001", "DEF-002", "DEF-003", "DEF-004", "DEF-005"])
@pytest.mark.parametrize("serverless,status", [(False, "NOT_VERIFIED"), (True, "PLAN_ONLY")])
def test_answer_claims_no_resolved_defect_when_nothing_ran(
    monkeypatch, local_env, no_subprocess, defect_id, serverless, status
):
    if serverless:
        monkeypatch.setenv("VERCEL", "1")
        monkeypatch.setenv("VERCEL_ENV", "development")
    data = client.post("/ai/rca/remediate", json={"defect_id": defect_id, "run_regression": False}).json()
    assert data["status"] == status
    assert data["defect_resolved"] is False
    assert data["diagnosis"] == f"DEFECT_NOT_VERIFIED_{defect_id}"


@pytest.mark.parametrize("defect_id", ["DEF-999", "NOT-A-DEFECT", "", "A", "TIMEOUT"])
@pytest.mark.parametrize("serverless", [False, True])
def test_unknown_defect_id_is_refused_and_runs_nothing(monkeypatch, local_env, no_subprocess, defect_id, serverless):
    if serverless:
        monkeypatch.setenv("VERCEL", "1")
        monkeypatch.setenv("VERCEL_ENV", "development")
    resp = client.post("/ai/rca/remediate", json={"defect_id": defect_id, "run_regression": True})
    assert resp.status_code == 200
    data = resp.json()
    assert set(data) == PLAN_ONLY_KEYS
    assert data["status"] == "UNKNOWN_DEFECT"
    assert data["defect_resolved"] is False
    assert data["regression_passed"] is False
    assert data["quality_gate_passed"] is False
    assert data["tests_executed"] == data["tests_passed"] == data["tests_failed"] == 0
    assert data["patch"]["diff"] == ""
    assert "Unknown defect ID" in data["violations"][0]


def test_vercel_preview_deploy_is_stopped_by_the_edge_middleware_first(monkeypatch, local_env, no_subprocess):
    monkeypatch.setenv("VERCEL", "1")
    monkeypatch.setenv("VERCEL_ENV", "preview")
    resp = client.post("/ai/rca/remediate", json={"defect_id": "DEF-001"})
    assert resp.status_code == 403
