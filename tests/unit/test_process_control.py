"""Regression coverage for browser process cleanup and fail-closed release execution."""

import asyncio
import subprocess
import sys
import time
from types import SimpleNamespace

import pytest

import orchestrator
from tests.helpers.rag_report import write_rag_report
from process_control import run_with_process_tree_timeout


def test_bounded_runner_returns_status_and_output(tmp_path):
    result = run_with_process_tree_timeout(
        [sys.executable, "-c", "import sys; print('ready'); print('error', file=sys.stderr); sys.exit(3)"],
        cwd=str(tmp_path),
        timeout=10,
    )
    assert (result.returncode, result.stdout.strip(), result.stderr.strip()) == (3, "ready", "error")


def test_timeout_stops_detached_child_before_it_can_continue(tmp_path):
    started = tmp_path / "started"
    leaked = tmp_path / "leaked"
    child = (
        "import sys,time; from pathlib import Path; Path(sys.argv[1]).touch(); time.sleep(2); Path(sys.argv[2]).touch()"
    )
    parent = (
        "import os,subprocess,sys,time; "
        "kwargs = {'creationflags': subprocess.CREATE_NEW_PROCESS_GROUP} "
        "if os.name=='nt' else {'start_new_session': True}; "
        "subprocess.Popen([sys.executable, '-c', *sys.argv[1:]], **kwargs); "
        "time.sleep(20)"
    )
    with pytest.raises(subprocess.TimeoutExpired):
        run_with_process_tree_timeout(
            [sys.executable, "-c", parent, child, str(started), str(leaked)],
            cwd=str(tmp_path),
            timeout=1,
        )
    assert started.exists(), "Test child must have been launched before the timeout."
    time.sleep(2)
    assert not leaked.exists(), "A detached server survived the runner timeout."


def test_playwright_timeout_clears_old_and_partial_report(tmp_path, monkeypatch):
    monkeypatch.setattr(orchestrator, "_REPO_ROOT", tmp_path)
    monkeypatch.setattr(orchestrator, "_get_orchestration_timeout_seconds", lambda: 1)
    monkeypatch.setenv("BASE_URL", "https://invalid.example")
    report = tmp_path / "browser report.json"
    report.write_text("stale")

    def timeout(cmd, *, cwd, env, timeout):
        assert not report.exists()
        assert cmd[0] == "node" and cmd[-1] == "test"
        assert "BASE_URL" not in env
        assert env["PLAYWRIGHT_JSON_OUTPUT_FILE"] == str(report)
        report.write_text("partial")
        raise subprocess.TimeoutExpired(cmd, timeout)

    monkeypatch.setattr(orchestrator, "run_with_process_tree_timeout", timeout)
    assert orchestrator.ExecutionAgent().run_playwright(report)[0] == 124
    assert not report.exists()


@pytest.mark.parametrize(
    "run_e2e,pytest_code,ui_code,pytest_status,ui_status,rag_report,verdict",
    [
        (True, 0, 0, "PASS", "PASS", True, "PRODUCTION_READY"),
        (True, 0, 0, "PASS", "PASS", False, "CONDITIONAL"),
        (True, 124, 0, "PASS", "PASS", True, "NOT_READY"),
        (True, 0, 124, "PASS", "PASS", True, "NOT_READY"),
        (True, 0, 0, "PASS", None, True, "NOT_READY"),
        (True, 0, 0, "PASS", "SKIPPED", True, "NOT_READY"),
        (False, 0, 0, "PASS", "PASS", True, "CONDITIONAL"),
    ],
)
def test_orchestrator_requires_each_requested_suite_to_pass(
    tmp_path,
    monkeypatch,
    run_e2e,
    pytest_code,
    ui_code,
    pytest_status,
    ui_status,
    rag_report,
    verdict,
):
    if rag_report:
        write_rag_report(tmp_path, "a" * 40)
    monkeypatch.setattr(orchestrator, "_REPO_ROOT", tmp_path)
    monkeypatch.setattr(orchestrator, "get_current_git_sha", lambda: "a" * 40)
    monkeypatch.setattr(
        orchestrator,
        "EvidenceEngine",
        lambda: orchestrator_evidence(
            pytest_status,
            ui_status,
            expected_complete=verdict == "PRODUCTION_READY" or not rag_report,
        ),
    )
    master = orchestrator.MasterOrchestrator()
    monkeypatch.setattr(
        master.discovery,
        "run",
        lambda: {
            "status": "PASSED",
            "elapsed_ms": 0,
            "total_capabilities": 2,
        },
    )
    monkeypatch.setattr(master.planning, "run", lambda: {"status": "PASSED", "elapsed_ms": 0})
    monkeypatch.setattr(master.security, "run", lambda path: {"status": "PASSED", "elapsed_ms": 0})
    monkeypatch.setattr(master.execution, "run_pytest", lambda path: (pytest_code, ""))
    monkeypatch.setattr(master.execution, "run_playwright", lambda path: (ui_code, ""))
    report = asyncio.run(master.execute_autonomous_loop(run_e2e=run_e2e))
    assert report.overall_status == verdict
    if not rag_report:
        assert report.quality_gate_status == "FAILED"


def test_patch_check_does_not_reduce_the_open_defects(tmp_path, monkeypatch):
    monkeypatch.setattr(orchestrator, "_REPO_ROOT", tmp_path)
    monkeypatch.setattr(orchestrator, "get_current_git_sha", lambda: "a" * 40)
    monkeypatch.setattr(
        orchestrator, "EvidenceEngine", lambda: orchestrator_evidence("FAIL", None, expected_complete=False)
    )
    master = orchestrator.MasterOrchestrator()
    passed = {"status": "PASSED", "elapsed_ms": 0}
    monkeypatch.setattr(master.discovery, "run", lambda: passed | {"total_capabilities": 1})
    monkeypatch.setattr(master.planning, "run", lambda: passed)
    monkeypatch.setattr(master.security, "run", lambda path: passed)
    monkeypatch.setattr(master.execution, "run_pytest", lambda path: (1, ""))
    monkeypatch.setattr(master.repair, "remediate_defect", lambda defect: {"success": True, "elapsed_ms": 0})

    report = asyncio.run(master.execute_autonomous_loop(target_defect="DEF-001"))

    assert (report.defects_found, report.defects_fixed, report.remaining_defects) == (1, 0, 1)


def orchestrator_evidence(pytest_status, ui_status, *, expected_complete):
    def summarize(records, *, run_id, execution_complete, tested_revision):
        assert execution_complete is expected_complete
        assert tested_revision == ("a" * 40 if expected_complete else None)
        statuses = [record.status for record in records]
        return SimpleNamespace(
            total_tests=len(records),
            passed_tests=statuses.count("PASS"),
            skipped_tests=statuses.count("SKIPPED"),
            failed_tests=statuses.count("FAIL"),
            pass_rate=statuses.count("PASS") / len(records),
        )

    return SimpleNamespace(
        parse_junit_xml=lambda path: [SimpleNamespace(status=pytest_status, commit_sha="a" * 40)],
        parse_playwright_json=lambda path: (
            [SimpleNamespace(status=ui_status, commit_sha="a" * 40)] if ui_status else []
        ),
        save_run_summary=summarize,
    )


def test_registry_playwright_timeout_does_not_reuse_report(tmp_path, monkeypatch):
    from autonomous import tools

    monkeypatch.setattr(tools, "_REPO_ROOT", tmp_path)
    monkeypatch.setenv("QA_TOOL_TIMEOUT_SECONDS", "1")
    report = tmp_path / "test-results" / "autonomous-ui-report.json"
    report.parent.mkdir()
    report.write_text("stale")

    def timeout(cmd, *, cwd, env, timeout):
        assert not report.exists()
        assert cmd[-2:] == ["--", "tests/ui/example.spec.ts"]
        assert env["PLAYWRIGHT_JSON_OUTPUT_FILE"] == str(report)
        report.write_text("partial")
        raise subprocess.TimeoutExpired(cmd, timeout)

    monkeypatch.setattr(tools, "run_with_process_tree_timeout", timeout)
    with pytest.raises(subprocess.TimeoutExpired):
        tools.ToolRegistry()._tool_playwright_runner(
            specs=["tests/ui/example.spec.ts"],
            json_report=str(report.relative_to(tmp_path)),
        )
    assert not report.exists()
    with pytest.raises(ValueError, match="under test-results"):
        tools.ToolRegistry()._tool_playwright_runner(json_report="../outside.json")
