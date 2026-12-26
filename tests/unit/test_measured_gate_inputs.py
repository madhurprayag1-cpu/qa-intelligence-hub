"""The local gates use measured RAG scores, and the local file tools stay in the repository.

A missing, unreadable, incomplete or foreign benchmark report fails the gate;
no score is ever assumed. The same holds for the payload pattern report.
"""

import asyncio
import json
import subprocess
from types import SimpleNamespace

import pytest

import orchestrator
from autonomous import factory, release_gate, tools
from autonomous.agent_framework import FixAgent
from autonomous.contracts import AgentPermission, AgentResult
from autonomous.goal_engine import GoalEngine
from autonomous.rag_report import RAG_REPORT_PATH, read_rag_measurement
from autonomous.state_store import StateStore
from autonomous.task_graph import TaskNode
from run_rag_benchmark import run_benchmark
from tests.helpers.rag_report import GOOD_METRICS, write_rag_report

REVISION = "a" * 40
SCORE_FIELDS = {
    "groundedness": "rag_groundedness_score",
    "context_relevance": "rag_context_relevance_score",
    "citation_accuracy": "rag_citation_accuracy_score",
    "truthful_refusal": "rag_truthful_refusal_score",
}


@pytest.fixture
def repo(monkeypatch, tmp_path):
    """An empty repository root for the tools, with a fixed revision."""
    root = tmp_path / "repo"
    root.mkdir()
    monkeypatch.setattr(tools, "_REPO_ROOT", root)
    monkeypatch.setattr(tools, "_candidate_revision", lambda: REVISION)
    return root


def _tool_gate(policy="PRODUCTION_STRICT"):
    return tools.ToolRegistry()._tool_quality_gate_evaluator(10, 10, 0, policy_name=policy)


def _orchestrator_gate(root, security_findings=0):
    rag = read_rag_measurement(root, REVISION)
    return orchestrator.ReleaseGovernanceAgent().evaluate(
        total_tests=10,
        passed_tests=10,
        failed_tests=0,
        critical_defects=0,
        security_findings=security_findings,
        rag=rag,
    )


# --- Gate inputs --------------------------------------------------------------


def test_gate_signals_equal_the_benchmark_report(repo, monkeypatch):
    monkeypatch.setenv("GITHUB_SHA", REVISION)
    report = asyncio.run(run_benchmark())
    path = repo / RAG_REPORT_PATH
    path.parent.mkdir()
    path.write_text(json.dumps(report), encoding="utf-8")

    result = _orchestrator_gate(repo)

    assert {name: result.signals[field] for name, field in SCORE_FIELDS.items()} == {
        name: report["metrics"][name] for name in SCORE_FIELDS
    }
    assert result.status == "PASSED"
    gate = _tool_gate()
    assert gate["passed"] is True
    assert gate["rag_evaluation"]["status"] == "MEASURED"


@pytest.mark.parametrize("policy", ["PRODUCTION_STRICT", "STAGING_STANDARD", "DEV_PR_FAST"])
def test_missing_report_fails_the_gate_under_every_policy(repo, policy):
    gate = _tool_gate(policy)
    assert gate["passed"] is False
    assert gate["status"] == "FAILED"
    assert gate["rag_evaluation"]["status"] == "NOT_MEASURED"
    assert "RAG evaluation not measured" in gate["violations"][0]


def test_missing_report_leaves_the_scores_unset(repo):
    result = _orchestrator_gate(repo)
    assert result.passed is False
    assert [result.signals[field] for field in SCORE_FIELDS.values()] == [None] * 4


@pytest.mark.parametrize(
    "change",
    [
        {"metadata": {"revision": "b" * 40}},
        {"metadata": {"revision": "local-unresolved"}},
        {"metadata": {}},
        {"metrics": {k: v for k, v in GOOD_METRICS.items() if k != "groundedness"}},
        {"metrics": GOOD_METRICS | {"groundedness": "0.97"}},
        {"metrics": GOOD_METRICS | {"groundedness": True}},
        {"metrics": GOOD_METRICS | {"groundedness": float("nan")}},
        {"metrics": GOOD_METRICS | {"groundedness": 1.2}},
        {"metrics": GOOD_METRICS | {"groundedness": 10**400}},
        {"total_queries": 0},
        {"failed_queries": None},
        {"passed_queries": 0},
        {"passed_queries": 0, "failed_queries": 15},
        {"passed_queries": None},
        {"passed_queries": True},
    ],
)
def test_doubtful_report_counts_as_not_measured(repo, change):
    write_rag_report(repo, REVISION, **change)
    gate = _tool_gate()
    assert gate["passed"] is False
    assert gate["rag_evaluation"]["status"] == "NOT_MEASURED"


@pytest.mark.parametrize(
    "revision",
    ["UNKNOWN_COMMIT", "local-unresolved", "", None, "a" * 39, "a" * 41, "A" * 40, "g" * 40, "a" * 40 + "\n", "0" * 40],
)
def test_revision_that_is_no_commit_sha_counts_as_not_measured(repo, monkeypatch, revision):
    """Two equal values prove nothing when neither names a commit."""
    monkeypatch.setattr(tools, "_candidate_revision", lambda: revision)
    write_rag_report(repo, revision)

    gate = _tool_gate()

    assert gate["passed"] is False
    assert gate["rag_evaluation"]["status"] == "NOT_MEASURED"
    assert read_rag_measurement(repo, REVISION).usable is False


def test_report_of_a_commit_is_not_used_when_the_current_revision_is_unknown(repo, monkeypatch):
    write_rag_report(repo, REVISION)
    assert _tool_gate()["passed"] is True
    monkeypatch.setattr(tools, "_candidate_revision", lambda: "UNKNOWN_COMMIT")
    assert _tool_gate()["passed"] is False


@pytest.mark.parametrize("content", ["", "{not json", "[]", '{"metrics": 1}', pytest.param("[" * 200_000, id="nested")])
def test_unreadable_report_fails_the_gate(repo, content):
    write_rag_report(repo, REVISION).write_text(content, encoding="utf-8")
    assert _tool_gate()["passed"] is False


def test_low_score_and_failed_questions_fail_the_gate(repo):
    write_rag_report(repo, REVISION, GOOD_METRICS | {"groundedness": 0.5})
    assert any("groundedness score 0.50" in v for v in _tool_gate()["violations"])

    write_rag_report(repo, REVISION, failed_queries=1)
    gate = _tool_gate()
    assert gate["passed"] is False
    assert gate["violations"] == ["RAG benchmark: 1 of 15 questions failed"]


# --- Payload pattern report -----------------------------------------------------

CLEAN_SCAN = {"status": "SECURE", "total_scans": 5, "vulnerabilities_count": 0, "compliance_rate": 1.0, "findings": []}
SCAN_WITH_FINDINGS = CLEAN_SCAN | {"status": "VULNERABLE", "vulnerabilities_count": 2, "compliance_rate": 0.6}
UNUSABLE_SCANS = {
    "missing": None,
    "empty": "",
    "not-json": "{not json",
    "list": "[]",
    "no-count": json.dumps({"status": "SECURE"}),
    "text-count": json.dumps(CLEAN_SCAN | {"vulnerabilities_count": "0"}),
    "boolean-count": json.dumps(CLEAN_SCAN | {"vulnerabilities_count": False}),
    "nothing-scanned": json.dumps(CLEAN_SCAN | {"total_scans": 0}),
    "nested": "[" * 200_000,
}


@pytest.fixture
def scan(repo, monkeypatch):
    """Runs both pattern check steps with a scanner that writes ``report`` and exits with ``code``."""
    path = repo / "test-results" / "autonomous-security.json"
    monkeypatch.setattr(orchestrator, "_REPO_ROOT", repo)

    def run_steps(report, code=0):
        def fake_run(cmd, **kwargs):
            if report is not None:
                path.write_text(report if isinstance(report, str) else json.dumps(report), encoding="utf-8")
            return SimpleNamespace(returncode=code, stdout="", stderr="")

        monkeypatch.setattr(subprocess, "run", fake_run)
        steps = []
        for step in (
            lambda: orchestrator.SecurityAuditAgent().run(path),
            lambda: tools.ToolRegistry()._tool_security_scanner(),
        ):
            # A report of an earlier run is never read again.
            path.parent.mkdir(exist_ok=True)
            path.write_text(json.dumps(CLEAN_SCAN), encoding="utf-8")
            steps.append(step())
        return steps

    return run_steps


@pytest.mark.parametrize("report", UNUSABLE_SCANS.values(), ids=UNUSABLE_SCANS)
@pytest.mark.parametrize("code", [0, 1])
def test_pattern_check_without_a_readable_report_is_not_evaluated(scan, report, code):
    for step in scan(report, code):
        assert step["status"] == "NOT_EVALUATED"
        assert step["vulnerabilities"] is None
        assert step["compliance_rate"] is None


def test_pattern_check_reports_the_findings_of_the_report(scan):
    pipeline, tool = scan(SCAN_WITH_FINDINGS, 1)
    assert (pipeline["status"], pipeline["vulnerabilities"]) == ("FAILED", 2)
    assert (tool["status"], tool["vulnerabilities"]) == ("VULNERABLE", 2)
    pipeline, tool = scan(CLEAN_SCAN)
    assert (pipeline["status"], pipeline["vulnerabilities"]) == ("PASSED", 0)
    assert (tool["status"], tool["vulnerabilities"]) == ("SECURE", 0)


def test_pattern_check_that_times_out_is_not_evaluated(repo, monkeypatch):
    def timeout(cmd, **kwargs):
        raise subprocess.TimeoutExpired(cmd, 1)

    monkeypatch.setattr(subprocess, "run", timeout)
    step = orchestrator.SecurityAuditAgent().run(repo / "scan.json")
    assert (step["status"], step["exit_code"], step["vulnerabilities"]) == ("NOT_EVALUATED", 124, None)


def test_gate_fails_when_the_pattern_check_was_not_evaluated(repo):
    write_rag_report(repo, REVISION)
    assert _orchestrator_gate(repo).status == "PASSED"

    result = _orchestrator_gate(repo, security_findings=None)

    assert (result.passed, result.status) == (False, "FAILED")
    assert result.violations == ["Payload pattern check not evaluated: no readable report"]


@pytest.mark.parametrize("discover, scan_status", [("FAILED", "PASSED"), ("PASSED", "NOT_EVALUATED")])
def test_pipeline_is_not_production_ready_with_a_step_that_did_not_run(repo, monkeypatch, discover, scan_status):
    record = SimpleNamespace(status="PASS", commit_sha=REVISION)
    summary = SimpleNamespace(total_tests=2, passed_tests=2, failed_tests=0, skipped_tests=0, pass_rate=1.0)
    evidence = SimpleNamespace(
        parse_junit_xml=lambda path: [record],
        parse_playwright_json=lambda path: [record],
        save_run_summary=lambda records, **kwargs: summary,
    )
    write_rag_report(repo, REVISION)
    monkeypatch.setattr(orchestrator, "_REPO_ROOT", repo)
    monkeypatch.setattr(orchestrator, "get_current_git_sha", lambda: REVISION)
    monkeypatch.setattr(orchestrator, "EvidenceEngine", lambda: evidence)
    master = orchestrator.MasterOrchestrator()
    found = {"status": discover, "elapsed_ms": 0, "total_capabilities": 2}
    if discover == "FAILED":
        found["error"] = "collection failed"
    monkeypatch.setattr(master.discovery, "run", lambda: found)
    monkeypatch.setattr(master.execution, "run_pytest", lambda path: (0, ""))
    monkeypatch.setattr(master.execution, "run_playwright", lambda path: (0, ""))
    vulnerabilities = 0 if scan_status == "PASSED" else None
    monkeypatch.setattr(
        master.security,
        "run",
        lambda path: {"status": scan_status, "elapsed_ms": 0, "vulnerabilities": vulnerabilities},
    )

    report = asyncio.run(master.execute_autonomous_loop(run_e2e=True))

    assert report.overall_status != "PRODUCTION_READY"
    assert report.security_status == scan_status
    assert report.quality_gate_status == ("PASSED" if scan_status == "PASSED" else "FAILED")
    assert report.phases[0].errors == (["collection failed"] if discover == "FAILED" else [])


# --- rag_evaluator tool ---------------------------------------------------------


def _fake_run(root, *, write, code=0):
    def run(cmd, **kwargs):
        if write and any("run_rag_benchmark.py" in part for part in cmd):
            assert kwargs["env"]["GITHUB_SHA"] == REVISION
            write_rag_report(root, REVISION)
        return SimpleNamespace(returncode=code, stdout="", stderr="")

    return run


def test_rag_evaluator_returns_the_reported_scores(repo, monkeypatch):
    monkeypatch.setattr(subprocess, "run", _fake_run(repo, write=True))
    result = tools.ToolRegistry()._tool_rag_evaluator()
    assert result["passed"] is True
    assert result["groundedness_score"] == GOOD_METRICS["groundedness"]
    assert result["evaluated_cases"] == 15


def test_rag_evaluator_never_reuses_an_earlier_report(repo, monkeypatch):
    write_rag_report(repo, REVISION)
    monkeypatch.setattr(subprocess, "run", _fake_run(repo, write=False))
    result = tools.ToolRegistry()._tool_rag_evaluator()
    assert result["passed"] is False
    assert result["status"] == "NOT_MEASURED"
    assert result["groundedness_score"] is None


# --- A resumed run measures again when the report is not usable ---------------------

RAG_AND_LATER = ["TASK-13-RAG-AUDIT", "TASK-15-DEFECT-RCA"]
RELEASE_TASKS = list(factory._FACTORY_EVIDENCE_TASKS)


def _resume(monkeypatch, repo, change=None):
    """Resume a completed saved run with the real runner; returns the tasks it ran and its report."""
    goals, store = GoalEngine(goals_dir=repo / "goals"), StateStore(base_dir=repo / "state")
    graph = goals.build_task_graph_for_goal(goals.create_goal_auto_001())
    for task in graph.tasks.values():
        task.status = (change or {}).get(task.task_id, "PASSED")
    store.state_file.write_text(
        json.dumps({"current_goal": "GOAL-AUTO-001", "task_graph": graph.to_dict()}), encoding="utf-8"
    )
    ran = []

    def execute(task, context=None):
        ran.append(task.task_id)
        passed = True
        if task.task_id == "TASK-13-RAG-AUDIT":
            write_rag_report(repo, REVISION)
        if task.task_id == "TASK-19-RELEASE-GATE":
            passed = _tool_gate()["passed"]
        return AgentResult(task.agent_id, task.task_id, "PASS" if passed else "FAIL", error_message="gate failed")

    final = SimpleNamespace(final_verdict="RELEASE_BLOCKED", lifecycle_state="DEVELOPMENT_COMPLETE", to_dict=dict)
    manager = SimpleNamespace(execute_full_release_lifecycle=lambda **kwargs: final)
    monkeypatch.setattr(release_gate, "ReleasePromotionManager", lambda: manager)
    monkeypatch.setattr(factory, "GoalEngine", lambda: goals)
    monkeypatch.setattr(factory, "StateStore", lambda: store)
    agents = SimpleNamespace(get_agent=lambda agent_id: SimpleNamespace(execute=execute))
    return ran, factory.AutonomousExecutionEngine(agents=agents).run_goal()


@pytest.mark.parametrize(
    "saved_report",
    [None, {"revision": "b" * 40}, {"revision": REVISION, "failed_queries": 1}],
    ids=["missing", "other-commit", "failed-questions"],
)
def test_resumed_run_measures_rag_again_without_a_usable_report(repo, monkeypatch, saved_report):
    if saved_report:
        write_rag_report(repo, **saved_report)
    ran, report = _resume(monkeypatch, repo)
    assert ran == RAG_AND_LATER + RELEASE_TASKS
    assert report.completed_tasks == report.total_tasks


def test_resumed_run_keeps_a_usable_rag_audit(repo, monkeypatch):
    write_rag_report(repo, REVISION)
    ran, report = _resume(monkeypatch, repo)
    assert ran == RELEASE_TASKS
    assert report.completed_tasks == report.total_tasks


def test_resumed_run_recovers_from_a_failed_rag_audit(repo, monkeypatch):
    blocked = {"TASK-13-RAG-AUDIT": "FAILED", "TASK-15-DEFECT-RCA": "BLOCKED"} | dict.fromkeys(RELEASE_TASKS, "BLOCKED")
    ran, report = _resume(monkeypatch, repo, blocked)
    assert ran == RAG_AND_LATER + RELEASE_TASKS
    assert report.failed_tasks == 0


# --- Patch checks fix nothing -----------------------------------------------------


def test_unknown_defect_is_refused_after_one_attempt():
    result = orchestrator.AutonomousRepairAgent().remediate_defect("DEF-999")
    assert result["success"] is False
    assert result["attempts"] == 1
    assert "Unknown defect ID" in result["resolution_details"]


def test_fix_agent_reports_an_unknown_defect_as_a_failure():
    task = TaskNode("fix", "Fix", "", "FixAgent", metadata={"defect_id": "DEF-999"})
    result = FixAgent().execute(task)
    assert result.status == "FAIL"
    assert result.findings == [{"remediation_status": "UNKNOWN_DEFECT", "tests_executed": 0}]


# --- Historical records -------------------------------------------------------------


def test_labelled_records_never_feed_a_new_run(tmp_path):
    store = StateStore(base_dir=tmp_path / "state")
    store.state_file.write_text('{"current_goal": "GOAL-AUTO-001"}', encoding="utf-8")
    assert store.load_latest_state() == {"current_goal": "GOAL-AUTO-001"}
    store.state_file.write_text('{"notice": "Historical.", "current_goal": "GOAL-AUTO-001"}', encoding="utf-8")
    assert store.load_latest_state() is None

    engine = GoalEngine(goals_dir=tmp_path / "goals")
    engine.create_goal_auto_001()
    path = tmp_path / "goals" / "GOAL-AUTO-001.json"
    assert engine.load_goal("GOAL-AUTO-001") is not None
    path.write_text(json.dumps({"notice": "Historical."} | json.loads(path.read_text(encoding="utf-8"))))
    assert engine.load_goal("GOAL-AUTO-001") is None


# --- Paths stay in the repository -----------------------------------------------------


@pytest.mark.parametrize(
    "tool,arguments",
    [
        ("repo_reader", {"file_path": "../outside/note.txt"}),
        ("file_editor", {"file_path": "../outside/note.txt", "content": "changed"}),
        ("file_editor", {"file_path": "link/note.txt", "content": "changed"}),
        ("repo_search", {"query": "original", "directory": "../outside"}),
        ("pytest_runner", {"junit_xml": "../outside/report.xml"}),
    ],
)
def test_tools_refuse_a_path_outside_the_repository(repo, monkeypatch, tool, arguments):
    outside = repo.parent / "outside"
    outside.mkdir()
    (outside / "note.txt").write_text("original", encoding="utf-8")
    (repo / "link").symlink_to(outside, target_is_directory=True)
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: pytest.fail("nothing may run"))

    call = tools.ToolRegistry().invoke(tool, AgentPermission.RELEASE, "test-agent", **arguments)

    assert call["status"] == "FAILED"
    assert call["error"] == "Path is outside the repository"
    assert [p.name for p in outside.iterdir()] == ["note.txt"]
    assert (outside / "note.txt").read_text(encoding="utf-8") == "original"


def test_tools_still_read_and_write_inside_the_repository(repo):
    registry = tools.ToolRegistry()
    assert registry._tool_file_editor("docs/new.txt", "text")["status"] == "WRITTEN"
    assert registry._tool_repo_reader("docs/new.txt")["content"] == "text"
    assert registry._tool_repo_search("text") == ["docs/new.txt"]
