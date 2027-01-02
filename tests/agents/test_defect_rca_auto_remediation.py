"""Tests of the template patch check for defects DEF-001 through DEF-005.

- A stored patch exists for each defect, and its text passes or fails the check.
- The impacted tests picked by regression_selector run on the code as it is.
- Success needs a passing patch check, green tests and a gate with measured RAG scores.
- POST /ai/rca/remediate returns the same result.
"""

import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import remediation
from app.main import app
from autonomous.rag_report import read_rag_measurement
from evidence_engine import get_current_git_sha
from tests.conftest import auth_headers
from tests.helpers.rag_report import GOOD_METRICS, write_rag_report
from agents import DefectRCAAgent
from regression_selector import select_regression_tests
from remediation import (
    SyntheticCodePatch,
    execute_remediation_workflow,
    normalize_defect_id,
    synthesize_code_patch,
    validate_defect_resolution,
)


REPO_ROOT = Path(__file__).resolve().parents[2]

# The routes under test need a QA staff token off Vercel (roadmap P1-6).
client = TestClient(app, headers=auth_headers("qa@qahub.io"))


@pytest.fixture(autouse=True)
def rag_report_root(monkeypatch, tmp_path):
    """The gate reads this test's benchmark report, not one left in test-results/."""
    monkeypatch.setattr(
        remediation, "read_rag_measurement", lambda _root, revision: read_rag_measurement(tmp_path, revision)
    )
    write_rag_report(tmp_path, get_current_git_sha())
    return tmp_path


# --- 1. Patch Synthesis Tests (DEF-001 through DEF-005) ---
@pytest.mark.parametrize(
    "defect_id,expected_name,expected_file",
    [
        ("DEF-001", "FARE_CALCULATION_OVERCHARGE", "backend/app/routers/bookings.py"),
        ("DEF-002", "STALE_SEAT_INVENTORY", "backend/app/routers/bookings.py"),
        ("DEF-003", "PAYMENT_GATEWAY_TIMEOUT", "backend/app/routers/payments.py"),
        ("DEF-004", "RAG_UNGROUNDED_HALLUCINATION", "ai-engine/rag.py"),
        ("DEF-005", "SCHEMA_CONTRACT_VIOLATION", "backend/app/routers/bookings.py"),
    ],
)
def test_synthesize_code_patch_all_five_defects(defect_id, expected_name, expected_file):
    """Verify code patch synthesis produces complete, structured patches for DEF-001 through DEF-005."""
    patch = synthesize_code_patch(defect_id)
    assert patch.defect_id == defect_id
    assert patch.defect_name == expected_name
    assert patch.target_file == expected_file
    assert len(patch.description) > 10
    assert len(patch.original_snippet) > 5
    assert len(patch.patched_snippet) > 5
    assert len(patch.explanation) > 10
    assert "---" in patch.diff and "+++" in patch.diff


def test_defect_alias_normalization():
    """Verify alias identifiers (e.g. CALCULATION_DRIFT, OVERBOOKING_RACE) map cleanly to standard defect IDs."""
    assert normalize_defect_id("CALCULATION_DRIFT") == "DEF-001"
    assert normalize_defect_id("OVERBOOKING_RACE") == "DEF-002"
    assert normalize_defect_id("UPSTREAM_GATEWAY_TIMEOUT") == "DEF-003"
    assert normalize_defect_id("RAG_UNGROUNDED_HALLUCINATION") == "DEF-004"
    assert normalize_defect_id("SCHEMA_CONTRACT_VIOLATION") == "DEF-005"
    assert normalize_defect_id("def-001") == "DEF-001"
    # DEF-005 is the schema contract defect; SQL injection is not a defect in this pack.
    assert normalize_defect_id("SQL_INJECTION_VULNERABILITY") == "SQL_INJECTION_VULNERABILITY"


# --- 2. Defect Resolution Verification ---
def test_validate_defect_resolution_def001_fare_calculation():
    """Verify DEF-001 patch strictly eliminates fare calculation markup."""
    patch = synthesize_code_patch("DEF-001")
    resolved, details = validate_defect_resolution("DEF-001", patch)
    assert resolved is True
    assert "drift eliminated" in details.lower()


def test_validate_defect_resolution_def002_overbooking_race():
    """Verify DEF-002 patch enforces capacity validation and 409 Conflict."""
    patch = synthesize_code_patch("DEF-002")
    resolved, details = validate_defect_resolution("DEF-002", patch)
    assert resolved is True
    assert "409 conflict" in details.lower()


def test_validate_defect_resolution_def003_gateway_timeout():
    """Verify DEF-003 patch replaces unhandled 504 with resilient PENDING_RETRY."""
    patch = synthesize_code_patch("DEF-003")
    resolved, details = validate_defect_resolution("DEF-003", patch)
    assert resolved is True
    assert "pending_retry" in details.lower()


def test_validate_defect_resolution_def004_rag_hallucination():
    """Verify DEF-004 patch enforces similarity threshold and truthful refusal."""
    patch = synthesize_code_patch("DEF-004")
    resolved, details = validate_defect_resolution("DEF-004", patch)
    assert resolved is True
    assert "truthful refusal" in details.lower()


def test_validate_defect_resolution_def005_contract_completeness():
    """Verify DEF-005 patch enforces complete schema serialization with passenger_email."""
    patch = synthesize_code_patch("DEF-005")
    resolved, details = validate_defect_resolution("DEF-005", patch)
    assert resolved is True
    assert "passenger_email" in details.lower()


# --- 3. Regression Impact Planning & Execution ---
def test_regression_impact_selection_for_defect_patches():
    """Verify regression selector accurately maps defect patch target files to impacted test suites."""
    plan_def001 = select_regression_tests(["backend/app/routers/bookings.py"])
    assert "tests/api/test_bookings.py" in plan_def001.selected_test_files

    plan_def003 = select_regression_tests(["backend/app/routers/payments.py"])
    assert "tests/api/test_payments.py" in plan_def003.selected_test_files

    plan_def004 = select_regression_tests(["ai-engine/rag.py"])
    assert any("ai" in t or "rag" in t for t in plan_def004.selected_test_files)


def test_regression_tests_run_when_started_from_the_backend_folder(monkeypatch):
    """The README starts the API from backend/, so the current folder is not the repository root."""
    monkeypatch.chdir(REPO_ROOT / "backend")
    is_green, passed, failed, _skipped, errors = remediation.execute_in_process_regression(
        ["tests/unit/test_openapi_diff.py"]
    )
    assert (is_green, failed, errors) == (True, 0, [])
    assert passed > 0


@pytest.mark.parametrize("defect_id", ["DEF-001", "DEF-002", "DEF-003", "DEF-004", "DEF-005"])
def test_every_picked_test_file_runs_from_the_repository_root(monkeypatch, defect_id):
    monkeypatch.chdir(REPO_ROOT / "backend")
    started = []
    real_run = subprocess.run

    def fake_pytest(command, **kwargs):
        if "pytest" not in command:
            return real_run(command, **kwargs)
        started.append((command[-1], Path(kwargs["cwd"])))
        return subprocess.CompletedProcess(command, 0, stdout="2 passed in 0.01s\n", stderr="")

    monkeypatch.setattr(subprocess, "run", fake_pytest)
    result = execute_remediation_workflow(defect_id, run_regression=True)
    assert started == [(name, REPO_ROOT) for name in result.regression_plan.selected_test_files]
    assert result.tests_executed == 2 * len(started) > 0


@pytest.mark.parametrize("folder", [".", "backend"])
def test_only_test_files_of_the_regression_map_can_run(monkeypatch, folder):
    monkeypatch.chdir(REPO_ROOT / folder)
    monkeypatch.setattr(subprocess, "run", lambda *_args, **_kwargs: pytest.fail("a file outside the map was run"))
    outside = [
        "tests/conftest.py",
        "tests/api/../api/test_bookings.py",
        str(REPO_ROOT / "tests" / "api" / "test_bookings.py"),
        "../README.md",
        "-V",
    ]
    assert remediation.execute_in_process_regression(outside) == (True, 0, 0, 0, [])


# --- 4. Autonomous Remediation Workflow Tests ---
@pytest.mark.parametrize("defect_id", ["DEF-001", "DEF-002", "DEF-003", "DEF-004", "DEF-005"])
def test_remediation_workflow_verified_success(defect_id):
    """The patch text check, the regression tests on the code as it is and the Quality Gate all pass."""
    result = execute_remediation_workflow(
        defect_id=defect_id,
        run_regression=True,
        policy_name="PRODUCTION_STRICT",
    )
    assert result.status == "VERIFIED_SUCCESS"
    assert result.defect_resolved is True
    assert result.regression_passed is True
    assert result.quality_gate_passed is True
    assert result.tests_executed > 0
    assert result.tests_failed == 0
    assert len(result.violations) == 0


def _green_run(monkeypatch, passed=3):
    monkeypatch.setattr(remediation, "execute_in_process_regression", lambda files: (True, passed, 0, 0, []))


def test_gate_uses_the_reported_rag_scores(monkeypatch):
    _green_run(monkeypatch)
    result = execute_remediation_workflow("DEF-001", run_regression=True)
    assert result.status == "VERIFIED_SUCCESS"
    assert result.quality_gate_result.signals["rag_groundedness_score"] == GOOD_METRICS["groundedness"]
    assert "The patch was not applied. 3 regression tests ran on the code as it is." in result.resolution_details


def test_missing_rag_report_is_not_verified(monkeypatch, rag_report_root):
    _green_run(monkeypatch)
    (rag_report_root / "test-results" / "rag-eval-report.json").unlink()
    result = execute_remediation_workflow("DEF-001", run_regression=True)
    assert result.status == "NOT_VERIFIED"
    assert result.quality_gate_passed is False
    assert result.quality_gate_result.signals["rag_groundedness_score"] is None


def test_low_rag_score_blocks_the_gate(monkeypatch, rag_report_root):
    _green_run(monkeypatch)
    write_rag_report(rag_report_root, get_current_git_sha(), GOOD_METRICS | {"groundedness": 0.5})
    result = execute_remediation_workflow("DEF-001", run_regression=True)
    assert result.status == "REJECTED_REGRESSION_FAILURE"
    assert result.quality_gate_passed is False


def test_empty_regression_run_is_not_verified(monkeypatch):
    _green_run(monkeypatch, passed=0)
    result = execute_remediation_workflow("DEF-001", run_regression=True)
    assert result.status == "NOT_VERIFIED"
    assert result.regression_passed is False
    assert result.tests_executed == result.tests_passed == 0


@pytest.mark.parametrize(
    "outcome,rag_scores,status",
    [
        ((True, 0, 0, 0, []), GOOD_METRICS, "NOT_VERIFIED"),
        ((True, 3, 0, 0, []), None, "NOT_VERIFIED"),
        ((True, 3, 0, 0, []), GOOD_METRICS | {"groundedness": 0.5}, "REJECTED_REGRESSION_FAILURE"),
        ((False, 2, 1, 0, ["one test failed"]), GOOD_METRICS, "REJECTED_REGRESSION_FAILURE"),
    ],
    ids=["no-tests", "no-rag-report", "low-rag-score", "failed-test"],
)
def test_unverified_patch_does_not_claim_a_resolved_defect(monkeypatch, rag_report_root, outcome, rag_scores, status):
    monkeypatch.setattr(remediation, "execute_in_process_regression", lambda files: outcome)
    report = write_rag_report(rag_report_root, get_current_git_sha(), rag_scores)
    if rag_scores is None:
        report.unlink()
    result = execute_remediation_workflow("DEF-001", run_regression=True)
    assert result.status == status
    assert result.defect_resolved is False
    assert result.diagnosis == "DEFECT_NOT_VERIFIED_DEF-001"
    assert result.patch_text_passed is True


def test_failed_patch_text_is_an_unresolved_defect(monkeypatch):
    _green_run(monkeypatch)
    monkeypatch.setattr(remediation, "validate_defect_resolution", lambda *_args: (False, "expected change missing"))
    result = execute_remediation_workflow("DEF-001", run_regression=True)
    assert result.status == "REMEDIATION_FAILED"
    assert result.patch_text_passed is result.defect_resolved is False
    assert result.diagnosis == "UNRESOLVED_DEFECT"


@pytest.mark.parametrize("defect_id", ["DEF-999", "", "A", "TIMEOUT"])
def test_unknown_defect_has_no_patch(defect_id):
    with pytest.raises(remediation.UnknownDefectError):
        synthesize_code_patch(defect_id)
    result = execute_remediation_workflow(defect_id, run_regression=True)
    assert result.status == "UNKNOWN_DEFECT"
    assert result.defect_resolved is False
    assert result.tests_executed == 0


def test_remediation_fails_when_defect_not_resolved():
    """Verify that an invalid patch that fails functional resolution is rejected."""
    flawed_patch = SyntheticCodePatch(
        defect_id="DEF-001",
        defect_name="FARE_CALCULATION_OVERCHARGE",
        target_file="backend/app/routers/bookings.py",
        category="Financial Calculation",
        description="Flawed patch that still overcharges",
        original_snippet="total = round(base_fare * 1.35 + 49.99 + ancillary_total, 2)",
        patched_snippet="total = round(base_fare * 1.50 + 99.00, 2)",  # Still flawed
        explanation="Does not fix arithmetic overcharge",
        diff="--- flawed diff",
    )
    resolved, details = validate_defect_resolution("DEF-001", flawed_patch)
    assert resolved is False


# --- 5. DefectRCAAgent Integration Tests ---
@pytest.mark.anyio
async def test_defect_rca_agent_execute_remediation():
    """Verify DefectRCAAgent plans, synthesizes patch, executes regression, and verifies remediation."""
    agent = DefectRCAAgent()
    run = await agent.execute(
        task="Remediate defect DEF-001 fare calculation overcharge",
        context={"remediate": True, "defect_id": "DEF-001", "run_regression": True},
    )
    assert run.status == "COMPLETED"
    assert "RCA assistant, stored patch check: VERIFIED_SUCCESS" in run.output
    assert "DEF-001" in run.output
    assert "Target File" in run.output
    assert "Proposed Synthetic Code Patch" in run.output
    assert "**Defect Resolved**: `Not verified, the patch is not applied`" in run.output

    # Verify structured events emitted
    event_types = [e.event_type for e in run.events]
    assert "CONTEXT_INGESTION" in event_types
    assert "DEFECT_IDENTIFIED" in event_types
    assert "PATCH_SYNTHESIZED" in event_types
    assert "REGRESSION_EXECUTED" in event_types
    assert "QUALITY_GATE_EVALUATED" in event_types
    assert "REMEDIATION_VERIFIED" in event_types


def _event_text(run, event_type):
    return next(e.description for e in run.events if e.event_type == event_type)


@pytest.mark.anyio
async def test_rca_report_says_not_run_when_nothing_ran():
    run = await DefectRCAAgent().execute(
        task="Check defect DEF-001", context={"defect_id": "DEF-001", "run_regression": False}
    )
    assert run.status == "FAILED"
    assert "RCA assistant, stored patch check: NOT_VERIFIED" in run.output
    assert "**Regression Passed**: `not run`" in run.output
    assert "**Quality Gate**: `not run`" in run.output
    assert _event_text(run, "REGRESSION_EXECUTED") == "Regression step: not run"
    assert _event_text(run, "QUALITY_GATE_EVALUATED").endswith("not run")


@pytest.mark.anyio
@pytest.mark.parametrize("defect_id", ["DEF-001", "DEF-002", "DEF-003", "DEF-004", "DEF-005", "DEF-999"])
async def test_rca_report_claims_no_resolved_defect(defect_id):
    """The patch is never applied, so a good patch text is not a resolved defect."""
    run = await DefectRCAAgent().execute(
        task=f"Check defect {defect_id}", context={"defect_id": defect_id, "run_regression": False}
    )
    patch_text = "failed" if defect_id == "DEF-999" else "passed"
    assert f"**Patch Text Check**: `{patch_text}`" in run.output
    assert "**Defect Resolved**: `Not verified, the patch is not applied`" in run.output
    assert "Yes" not in run.output.split("####")[0]


@pytest.mark.anyio
@pytest.mark.parametrize(
    "outcome,regression_event",
    [
        ((False, 2, 1, 0, ["one test failed"]), "Regression step: 2 passed, 1 failed"),
        ((False, 0, 0, 0, ["collection error"]), "Regression step: 0 passed, 0 failed"),
    ],
    ids=["failed-test", "broken-run"],
)
async def test_rca_report_says_failed_when_the_regression_run_failed(monkeypatch, outcome, regression_event):
    monkeypatch.setattr(remediation, "execute_in_process_regression", lambda files: outcome)
    run = await DefectRCAAgent().execute(
        task="Check defect DEF-001", context={"defect_id": "DEF-001", "run_regression": True}
    )
    assert "stored patch check: REJECTED_REGRESSION_FAILURE" in run.output
    assert "**Regression Passed**: `❌ Failed`" in run.output
    assert _event_text(run, "REGRESSION_EXECUTED") == regression_event


@pytest.mark.anyio
async def test_defect_rca_agent_backward_compatibility_diagnostic_only():
    """Verify DefectRCAAgent preserves standard non-remediation diagnostic behavior."""
    agent = DefectRCAAgent()
    run = await agent.execute(
        task="Diagnose payment timeout error",
        context={"status_code": 504, "error_msg": "upstream gateway timeout"},
    )
    assert run.status == "COMPLETED"
    assert "RCA Diagnosis:" in run.output
    assert any(e.event_type == "RCA_DIAGNOSED" for e in run.events)
    # Remediation events should not be present
    assert not any(e.event_type == "PATCH_SYNTHESIZED" for e in run.events)


# --- 6. REST API Endpoint Integration Tests ---
def test_api_rca_remediate_endpoint_success():
    """Verify POST /ai/rca/remediate endpoint accepts request and returns verified remediation payload."""
    payload = {
        "defect_id": "DEF-001",
        "run_regression": True,
        "policy_name": "PRODUCTION_STRICT",
    }
    resp = client.post("/ai/rca/remediate", json=payload)
    assert resp.status_code == 200
    data = resp.json()

    assert data["defect_id"] == "DEF-001"
    assert data["status"] == "VERIFIED_SUCCESS"
    assert data["defect_resolved"] is True
    assert data["diagnosis"] == "DEFECT_RESOLVED_DEF-001"
    assert data["regression_passed"] is True
    assert data["quality_gate_passed"] is True
    assert "patch" in data
    assert data["patch"]["target_file"] == "backend/app/routers/bookings.py"
    assert "regression_plan" in data
    assert data["tests_executed"] > 0
    assert data["tests_failed"] == 0


@pytest.mark.anyio
async def test_unknown_defect_report_names_no_file_and_no_patch():
    run = await DefectRCAAgent().execute(
        task="Remediate defect DEF-999",
        context={"remediate": True, "defect_id": "DEF-999", "run_regression": True},
    )
    lookup = next(event for event in run.events if event.event_type == "PATCH_SYNTHESIZED")

    assert run.status == "FAILED"
    assert lookup.description == "No stored patch for defect ID DEF-999"
    assert "- **Target File**: `none`" in run.output
    assert "Proposed Synthetic Code Patch" not in run.output
    assert "```diff" not in run.output
