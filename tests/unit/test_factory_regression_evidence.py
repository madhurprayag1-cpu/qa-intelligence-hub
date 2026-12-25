"""Regression coverage for revision- and invocation-bound factory evidence."""

import json

import pytest

import evidence_engine
from autonomous import agent_framework, tools
from autonomous.agent_framework import EvidenceAgent, RegressionAgent, ReleaseAgent, _FactoryEvidence
from autonomous.release_gate import ReleasePromotionManager
from autonomous.task_graph import TaskNode
from autonomous.tools import ToolRegistry
from tests.helpers.rag_report import write_rag_report


_REVISION = "c" * 40
_TASKS = agent_framework._FACTORY_EVIDENCE_TASKS


@pytest.fixture
def candidate(monkeypatch, tmp_path):
    monkeypatch.setattr(agent_framework, "_REPO_ROOT", tmp_path)
    monkeypatch.setattr(agent_framework, "get_current_git_sha", lambda: _REVISION)
    monkeypatch.setattr(evidence_engine, "get_current_git_sha", lambda: _REVISION)
    monkeypatch.setattr(evidence_engine, "_EVIDENCE_DIR", tmp_path / "evidence")
    monkeypatch.setenv("QA_ENVIRONMENT", "test")
    monkeypatch.delenv("VERCEL_GIT_COMMIT_SHA", raising=False)
    monkeypatch.delenv("GITHUB_SHA", raising=False)
    return tmp_path


def execute_fixture(root, scenario, tool, **kwargs):
    xml = tool == "pytest_runner"
    key = "junit_xml" if xml else "report_path"
    relative = kwargs["junit_xml" if xml else "json_report"]
    artifact = root / relative
    if xml:
        skipped = scenario == "pytest_skip"
        artifact.write_text(
            '<testsuites><testsuite tests="1" failures="0" errors="0" '
            f'skipped="{int(skipped)}"><testcase classname="backend" name="unit">'
            + ("<skipped />" if skipped else "")
            + "</testcase></testsuite></testsuites>",
            encoding="utf-8",
        )
    elif scenario not in {"stale_only", "missing"}:
        if scenario == "lost_pytest_artifact":
            (artifact.parent / "pytest.xml").unlink()
        stats = {"expected": 1, "unexpected": 0, "skipped": 0, "flaky": 0}
        if scenario == "playwright_skip":
            stats["skipped"] = 1
        if scenario == "playwright_flaky":
            stats["flaky"] = 1
        artifact.write_text(
            json.dumps(
                {
                    "stats": stats,
                    "errors": [],
                    "suites": [
                        {
                            "file": "booking.spec.ts",
                            "specs": [
                                {
                                    "title": "flow",
                                    "tests": [{"results": [{"status": "passed"}]}],
                                }
                            ],
                        }
                    ]
                    if scenario != "stats_without_records"
                    else [],
                }
            ),
            encoding="utf-8",
        )
    exit_code = 124 if scenario == "playwright_timeout" and not xml else 0
    return {"status": "SUCCESS", "result": {key: relative, "exit_code": exit_code, "passed": exit_code == 0}}


def test_factory_publishes_and_consumes_only_the_current_full_regression(candidate, monkeypatch):
    registry = ToolRegistry()
    regression, publish, release = RegressionAgent(registry), EvidenceAgent(registry), ReleaseAgent(registry)
    current = _FactoryEvidence("factory-run-current")
    context = {"_factory_evidence": current}
    monkeypatch.setattr(regression, "invoke_tool", lambda tool, **kw: execute_fixture(candidate, "ok", tool, **kw))
    monkeypatch.setattr(ReleasePromotionManager, "execute_smoke_tests", lambda _: {"all_passed": True})
    # The release gate also needs the measured RAG scores of this revision.
    monkeypatch.setattr(tools, "_REPO_ROOT", candidate)
    monkeypatch.setattr(tools, "get_current_git_sha", lambda: _REVISION)
    write_rag_report(candidate, _REVISION)

    regression_task = TaskNode(_TASKS[0], "Regression", "", "RegressionAgent")
    publish_task = TaskNode(_TASKS[1], "Evidence", "", "EvidenceAgent")
    release_task = TaskNode(_TASKS[-1], "Release", "", "ReleaseAgent")
    result = regression.execute(regression_task, context)
    assert result.status == "PASS"
    assert len(result.evidence) == 2
    assert all((candidate / item["path"]).is_file() for item in result.evidence)
    assert publish.execute(publish_task, context).status == "PASS"
    summary = evidence_engine.EvidenceEngine().get_latest_evidence()
    assert summary.execution_complete is True
    assert summary.run_id == current.run_id and summary.commit_sha == _REVISION
    assert summary.passed_tests == 2
    assert release.execute(release_task, context).next_action == "PROMOTION_GATE"

    # A different invocation must not inherit this exact-revision, all-green run.
    wrong = {"_factory_evidence": _FactoryEvidence("factory-run-different")}
    assert release.execute(release_task, wrong).next_action == "BLOCK"


@pytest.mark.parametrize(
    "scenario",
    [
        "pytest_skip",
        "playwright_skip",
        "playwright_flaky",
        "playwright_timeout",
        "stats_without_records",
        "stale_only",
        "lost_pytest_artifact",
    ],
)
def test_factory_does_not_publish_partial_failed_or_stale_artifacts(candidate, monkeypatch, scenario):
    report_dir = candidate / "test-results"
    report_dir.mkdir()
    (report_dir / "playwright-report.json").write_text('{"stats": {"expected": 99}}', encoding="utf-8")
    registry = ToolRegistry()
    regression = RegressionAgent(registry)
    monkeypatch.setattr(regression, "invoke_tool", lambda tool, **kw: execute_fixture(candidate, scenario, tool, **kw))
    context = {"_factory_evidence": _FactoryEvidence("factory-run-blocked")}
    regression_task = TaskNode(_TASKS[0], "Regression", "", "RegressionAgent")
    assert regression.execute(regression_task, context).status == "FAIL"
    assert not context["_factory_evidence"].records
    evidence_task = TaskNode(_TASKS[1], "Evidence", "", "EvidenceAgent")
    assert EvidenceAgent(registry).execute(evidence_task, context).status == "FAIL"
    assert evidence_engine.EvidenceEngine().get_latest_evidence() is None


def test_factory_rejects_caller_claims_of_completeness(candidate):
    task = TaskNode(_TASKS[1], "Evidence", "", "EvidenceAgent")
    claims = {"_factory_evidence": {"run_id": "fake", "execution_complete": True, "revision": _REVISION}}
    assert EvidenceAgent().execute(task, claims).status == "FAIL"
    assert evidence_engine.EvidenceEngine().get_latest_evidence() is None


def test_factory_does_not_publish_if_revision_changes_during_save(candidate, monkeypatch):
    registry = ToolRegistry()
    regression = RegressionAgent(registry)
    current = _FactoryEvidence("factory-run-no-relabel")
    context = {"_factory_evidence": current}
    monkeypatch.setattr(regression, "invoke_tool", lambda tool, **kw: execute_fixture(candidate, "ok", tool, **kw))
    assert regression.execute(TaskNode(_TASKS[0], "Regression", "", "RegressionAgent"), context).status == "PASS"

    # The writer sees a different checkout even though the handoff guard just passed.
    monkeypatch.setattr(evidence_engine, "get_current_git_sha", lambda: "d" * 40)
    publish = EvidenceAgent(registry)
    assert publish.execute(TaskNode(_TASKS[1], "Evidence", "", "EvidenceAgent"), context).status == "FAIL"
    assert not current.published
    assert evidence_engine.EvidenceEngine().get_latest_evidence() is None


def test_resumed_factory_does_not_skip_release_evidence_tasks():
    from autonomous.factory import _reset_run_evidence_tasks
    from autonomous.task_graph import TaskGraph

    graph = TaskGraph()
    earlier = TaskNode("earlier", "Audit", "", "PlanningAgent", status="PASSED")
    graph.add_task(earlier)
    for task_id in _TASKS:
        graph.add_task(
            TaskNode(
                task_id,
                "Saved task",
                "",
                "EvidenceAgent",
                status="PASSED",
                result={"status": "PASS"},
                evidence_paths=["stale.json"],
                retries=2,
            )
        )
    _reset_run_evidence_tasks(graph)
    assert graph.get_task("earlier").status == "PASSED"
    for task_id in _TASKS:
        task = graph.get_task(task_id)
        assert (task.status, task.result, task.evidence_paths, task.retries) == ("PENDING", None, [], 0)
