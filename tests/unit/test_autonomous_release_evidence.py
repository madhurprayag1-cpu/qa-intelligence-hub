"""Exercise the release consumer with the real tool registry and stored evidence."""

import json
from datetime import datetime, timedelta, timezone

import pytest

import evidence_engine
from autonomous.agent_framework import ReleaseAgent
from autonomous.release_gate import ReleasePromotionManager, validate_candidate_manifest
from autonomous.task_graph import TaskNode
from autonomous import tools
from autonomous.tools import ToolRegistry
from tests.helpers.rag_report import write_rag_report


REVISION = "a" * 40


@pytest.fixture
def candidate(monkeypatch, tmp_path):
    monkeypatch.setenv("QA_ENVIRONMENT", "production")
    monkeypatch.setenv("VERCEL_GIT_COMMIT_SHA", REVISION)
    directory = tmp_path / "evidence"
    monkeypatch.setattr(evidence_engine, "_EVIDENCE_DIR", directory)
    monkeypatch.setattr(tools, "_REPO_ROOT", tmp_path)
    write_rag_report(tmp_path, REVISION)
    agent = ReleaseAgent(ToolRegistry())
    task = TaskNode("release", "Release", "", "ReleaseAgent")
    return directory, agent, task


def write_evidence(directory, **overrides):
    directory.mkdir()
    data = dict(
        run_id="fixture",
        total_tests=10,
        passed_tests=10,
        failed_tests=0,
        skipped_tests=0,
        pass_rate=100.0,
        total_duration_sec=1.0,
        timestamp="2026-01-01T00:00:00+00:00",
        environment="isolated",
        commit_sha=REVISION,
        execution_complete=True,
    )
    (directory / "latest_evidence.json").write_text(json.dumps(data | overrides), encoding="utf-8")


@pytest.mark.parametrize(
    "scenario", ["missing", "denied", "malformed", "failed", "skipped", "stale", "empty", "partial"]
)
def test_release_blocks_without_passing_candidate_evidence(candidate, monkeypatch, scenario):
    directory, agent, task = candidate
    if scenario == "denied":
        monkeypatch.setenv("QA_TOOL_TIMEOUT_SECONDS", "invalid")
    elif scenario == "malformed":
        write_evidence(directory, passed_tests=True)
    elif scenario == "failed":
        write_evidence(directory, passed_tests=9, failed_tests=1)
    elif scenario == "skipped":
        write_evidence(directory, passed_tests=9, skipped_tests=1)
    elif scenario == "stale":
        write_evidence(directory, commit_sha="b" * 40)
    elif scenario == "partial":
        write_evidence(directory, execution_complete=False)
    elif scenario == "empty":
        write_evidence(directory, total_tests=0, passed_tests=0)
    monkeypatch.setattr(
        ReleasePromotionManager,
        "execute_smoke_tests",
        lambda _: pytest.fail("current evidence is required before smoke checks"),
    )
    result = agent.execute(task)
    assert result.status == "FAIL"
    assert result.next_action == "BLOCK"
    assert result.error_message
    if scenario == "missing":
        assert not directory.exists()


@pytest.mark.parametrize("smoke_passed", [True, False])
def test_release_requires_both_current_evidence_and_smoke(candidate, monkeypatch, smoke_passed):
    directory, agent, task = candidate
    write_evidence(directory)
    monkeypatch.setattr(
        ReleasePromotionManager,
        "execute_smoke_tests",
        lambda _: {"all_passed": smoke_passed},
    )
    result = agent.execute(task)
    assert result.status == ("PASS" if smoke_passed else "FAIL")
    assert result.next_action == ("PROMOTION_GATE" if smoke_passed else "BLOCK")


def test_release_blocks_without_a_rag_report_of_this_revision(candidate, monkeypatch):
    directory, agent, task = candidate
    write_evidence(directory)
    write_rag_report(tools._REPO_ROOT, "b" * 40)
    monkeypatch.setattr(ReleasePromotionManager, "execute_smoke_tests", lambda _: {"all_passed": True})
    result = agent.execute(task)
    assert result.status == "FAIL"
    assert result.next_action == "BLOCK"
    assert "RAG evaluation not measured" in result.findings[0]["quality_gate"]["violations"][0]


# This is the independently configured policy, never derived from the candidate
# manifest. The release producer may require additional checks.
WORKFLOWS = {
    "backend": "ci.yml",
    "frontend": "ci.yml",
    "e2e": "ci.yml",
    "checkpoint": "ci.yml",
    "security": "ci.yml",
    "regression-fast-lane": "ci.yml",
    "workflow-lint": "supply-chain.yml",
    "sbom-and-scan (backend)": "supply-chain.yml",
    "sbom-and-scan (frontend)": "supply-chain.yml",
    "catalog": "evidence-check.yml",
    "ruff": "lint-python.yml",
    "mypy": "lint-python.yml",
    "Analyze (python)": "codeql.yml",
    "Analyze (javascript-typescript)": "codeql.yml",
    "E2E (firefox)": "nightly-cross-browser.yml",
    "E2E (webkit)": "nightly-cross-browser.yml",
    "E2E (mobile-chrome)": "nightly-cross-browser.yml",
    "E2E (mobile-safari)": "nightly-cross-browser.yml",
}
MANDATORY = set(WORKFLOWS)
NOW = datetime(2026, 12, 29, 18, tzinfo=timezone.utc)


def _ci_manifest():
    completed = (NOW - timedelta(minutes=10)).isoformat()
    return {
        "schema_version": 1,
        "candidate_sha": REVISION,
        "generated_at": NOW.isoformat(),
        "verdict": "GO",
        "blockers": [],
        "browser_projects": ["firefox", "webkit", "mobile-chrome", "mobile-safari"],
        "checks": {
            name: {
                "status": "completed",
                "conclusion": "success",
                "check_run_id": n,
                "app_id": 15368,
                "workflow_path": f".github/workflows/{WORKFLOWS[name]}",
                "workflow_run_id": 1000 if name.startswith("E2E (") else 1000 + n,
                "head_sha": REVISION,
                "completed_at": completed,
            }
            for n, name in enumerate(sorted(MANDATORY), 1)
        },
    }


def test_independent_candidate_manifest_requires_all_current_revision_checks():
    assert validate_candidate_manifest(_ci_manifest(), REVISION, required_checks=MANDATORY, now=NOW) == []


@pytest.mark.parametrize(
    "change",
    [
        {"candidate_sha": "b" * 40},
        {"generated_at": (NOW - timedelta(days=2)).isoformat()},
        {"generated_at": (NOW + timedelta(minutes=1)).isoformat()},
        {"generated_at": "2026-12-29T18:00:00"},
        {"schema_version": True},
        {"verdict": "NO_GO"},
        {"blockers": ["missing evidence"]},
        {"blockers": None},
        {"browser_projects": ["firefox", "webkit", "mobile-chrome"]},
        {"browser_projects": ["firefox", "webkit", "mobile-chrome", "mobile-chrome"]},
        {"checks": {}},
    ],
)
def test_independent_candidate_manifest_blocks_bad_root_fields(change):
    assert validate_candidate_manifest(_ci_manifest() | change, REVISION, required_checks=MANDATORY, now=NOW)


@pytest.mark.parametrize(
    "override",
    [
        {"head_sha": "b" * 40},
        {"status": "queued"},
        {"conclusion": "skipped"},
        {"conclusion": "failure"},
        {"conclusion": "neutral"},
        {"check_run_id": True},
        {"check_run_id": 0},
        {"app_id": 123},
        {"workflow_path": ".github/workflows/fake.yml"},
        {"workflow_run_id": False},
        {"workflow_run_id": 0},
        {"completed_at": "garbage"},
        {"completed_at": (NOW - timedelta(days=2)).isoformat()},
        {"completed_at": (NOW + timedelta(minutes=1)).isoformat()},
    ],
)
def test_independent_candidate_manifest_blocks_bad_check_fields(override):
    manifest = _ci_manifest()
    manifest["checks"]["backend"].update(override)
    assert validate_candidate_manifest(manifest, REVISION, required_checks=MANDATORY, now=NOW)


def test_independent_candidate_manifest_blocks_missing_and_reused_checks():
    manifest = _ci_manifest()
    manifest["checks"]["backend"]["check_run_id"] = manifest["checks"]["frontend"]["check_run_id"]
    assert validate_candidate_manifest(manifest, REVISION, required_checks=MANDATORY, now=NOW)
    manifest = _ci_manifest()
    del manifest["checks"]["checkpoint"]
    assert validate_candidate_manifest(manifest, REVISION, required_checks=MANDATORY, now=NOW)


def test_independent_candidate_manifest_blocks_cross_browser_runs_combined_from_different_matrices():
    manifest = _ci_manifest()
    manifest["checks"]["E2E (firefox)"]["workflow_run_id"] = 2000
    assert validate_candidate_manifest(manifest, REVISION, required_checks=MANDATORY, now=NOW)


def test_independent_candidate_manifest_cannot_choose_policy_or_accept_short_sha():
    manifest = _ci_manifest()
    assert validate_candidate_manifest(None, REVISION, required_checks=MANDATORY, now=NOW)
    assert validate_candidate_manifest(manifest, "abc123", required_checks=MANDATORY, now=NOW)
    assert validate_candidate_manifest(manifest, REVISION, required_checks={"backend"}, now=NOW)
