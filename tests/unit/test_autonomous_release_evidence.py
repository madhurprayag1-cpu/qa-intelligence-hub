"""Exercise the release consumer with the real tool registry and stored evidence."""

import json

import pytest

import evidence_engine
from autonomous.agent_framework import ReleaseAgent
from autonomous.release_gate import ReleasePromotionManager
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
