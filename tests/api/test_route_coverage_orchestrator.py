"""HTTP tests for POST /qa/orchestrator/run (no test called this route over HTTP).

The real loop runs the test suite in subprocesses, so these tests replace the
orchestrator with a recording fake and pin the HTTP contract:
- request options are forwarded to the loop, with PRODUCTION_STRICT as default;
- the response maps the run report and exposes only the documented phase keys;
- bad option types answer 422 before any run starts;
- the operation is denied in production and never starts a run there;
- QA_ORCHESTRATOR_RUN_ENABLED=false answers 503 and never starts a run;
  the default (true) keeps today's behaviour.
"""

import pytest

import orchestrator
from app.core.config import settings
from app.core.production_safety import ProductionSafetyMiddleware
from orchestrator import AutonomousRunReport, LoopPhaseResult
from tests.conftest import authenticated

RESPONSE_KEYS = {
    "run_id",
    "overall_status",
    "total_duration_sec",
    "total_capabilities",
    "executed_tests",
    "passed_tests",
    "failed_tests",
    "security_status",
    "quality_gate_status",
    "defects_found",
    "defects_fixed",
    "phases",
}


@pytest.fixture(autouse=True)
def _qa_staff_session(client):
    """These routes need a QA staff bearer token off Vercel (roadmap P1-6)."""
    with authenticated(client, "qa@qahub.io"):
        yield


class _FakeOrchestrator:
    calls: list = []

    def run_autonomous_loop(self, **kwargs):
        type(self).calls.append(kwargs)
        return AutonomousRunReport(
            run_id="RUN-S7-FAKE",
            timestamp="2026-12-14T00:00:00Z",
            overall_status="CONDITIONAL",
            total_duration_sec=1.5,
            phases=[
                LoopPhaseResult("DISCOVERY", "PASSED", 10.0, {"capabilities": 3}),
                LoopPhaseResult("EXECUTION", "FAILED", 20.0, {"failed": 1}, errors=["internal trace"]),
            ],
            total_capabilities=3,
            executed_tests=4,
            passed_tests=3,
            failed_tests=1,
            security_status="PASSED",
            quality_gate_status="FAILED",
            defects_found=1,
            defects_fixed=0,
            remaining_defects=1,
        )


@pytest.fixture
def fake_orchestrator(monkeypatch):
    _FakeOrchestrator.calls = []
    monkeypatch.setattr(orchestrator, "MasterAgentOrchestrator", _FakeOrchestrator)
    return _FakeOrchestrator


def test_run_uses_strict_defaults_and_maps_the_report(client, fake_orchestrator):
    response = client.post("/qa/orchestrator/run", json={})

    assert response.status_code == 200
    assert fake_orchestrator.calls == [
        {"policy_name": "PRODUCTION_STRICT", "filter_domain": None, "target_defect": None, "include_ui": False}
    ]
    body = response.json()
    assert set(body) == RESPONSE_KEYS
    assert body["run_id"] == "RUN-S7-FAKE"
    assert body["overall_status"] == "CONDITIONAL"
    assert body["executed_tests"] == body["passed_tests"] + body["failed_tests"]
    assert body["quality_gate_status"] == "FAILED"
    # Phase errors (internal traces) are not part of the public response.
    assert body["phases"] == [
        {"phase_name": "DISCOVERY", "status": "PASSED", "duration_ms": 10.0, "details": {"capabilities": 3}},
        {"phase_name": "EXECUTION", "status": "FAILED", "duration_ms": 20.0, "details": {"failed": 1}},
    ]


def test_run_forwards_caller_options(client, fake_orchestrator):
    options = {
        "policy_name": "STAGING_RELAXED",
        "filter_domain": "fintech",
        "target_defect": "DEF-FT-001",
        "include_ui": True,
    }

    response = client.post("/qa/orchestrator/run", json=options)

    assert response.status_code == 200
    assert fake_orchestrator.calls == [options]


def test_run_rejects_bad_option_types_without_starting(client, fake_orchestrator):
    response = client.post("/qa/orchestrator/run", json={"include_ui": "sometimes"})

    assert response.status_code == 422
    assert ["body", "include_ui"] in [error["loc"] for error in response.json()["detail"]]
    assert fake_orchestrator.calls == []


def test_run_is_denied_in_production_without_starting(client, fake_orchestrator, monkeypatch):
    monkeypatch.setattr(settings, "environment", "production")
    ProductionSafetyMiddleware.reset_rate_limits()

    response = client.post("/qa/orchestrator/run", json={})

    assert response.status_code == 403
    assert response.json()["detail"] == "This operation is disabled in the public production demo."
    assert fake_orchestrator.calls == []


def test_run_switch_defaults_to_enabled(monkeypatch):
    from app.core.config import Settings

    monkeypatch.delenv("QA_ORCHESTRATOR_RUN_ENABLED", raising=False)
    assert Settings(_env_file=None).qa_orchestrator_run_enabled is True


@pytest.mark.parametrize("raw", ["false", "0", "no", "off"])
def test_run_switch_reads_false_from_the_environment(monkeypatch, raw):
    from app.core.config import Settings

    monkeypatch.setenv("QA_ORCHESTRATOR_RUN_ENABLED", raw)
    assert Settings(_env_file=None).qa_orchestrator_run_enabled is False


def test_run_switched_off_answers_503_without_starting(client, fake_orchestrator, monkeypatch):
    monkeypatch.setattr(settings, "qa_orchestrator_run_enabled", False)

    response = client.post("/qa/orchestrator/run", json={})

    assert response.status_code == 503
    assert response.json() == {
        "detail": "The test orchestrator run is disabled on this deployment (QA_ORCHESTRATOR_RUN_ENABLED=false)"
    }
    assert fake_orchestrator.calls == []


def test_run_switched_on_explicitly_still_runs(client, fake_orchestrator, monkeypatch):
    monkeypatch.setattr(settings, "qa_orchestrator_run_enabled", True)

    response = client.post("/qa/orchestrator/run", json={})

    assert response.status_code == 200
    assert len(fake_orchestrator.calls) == 1
