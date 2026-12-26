"""Run records of the scripted pipeline stay local: none is in git, and the paths a run writes are git-ignored.

The records of old local runs were removed from the repository. A record in
git reads like current evidence, so a new one must not come back by accident.
"""

import json
import re
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from autonomous import factory, goal_engine, release_gate, state_store
from autonomous.contracts import AgentResult
from autonomous.release_gate import ReleasePromotionManager

REPO_ROOT = Path(__file__).resolve().parents[2]
AUTONOMOUS = REPO_ROOT / ".qa" / "autonomous"
RELEASE_REPORT = "reports/RELEASE_PR_PROMOTION.md"


def _git(*args: str, stdin: str = "") -> list[str]:
    result = subprocess.run(["git", *args], cwd=REPO_ROOT, input=stdin, capture_output=True, encoding="utf-8")
    assert result.returncode in (0, 1), result.stderr  # check-ignore answers 1 for "nothing is ignored"
    return result.stdout.splitlines()


def _ignored(paths: list[str]) -> list[str]:
    """The paths that .gitignore covers, whether or not git tracks them."""
    return _git("check-ignore", "--no-index", "--stdin", stdin="\n".join(paths))


@pytest.fixture
def new_run(monkeypatch, tmp_path) -> dict[str, str]:
    """Every file that one full pipeline run writes (path -> text). The real runner, with steps that only pass."""
    root = tmp_path / "repo"
    monkeypatch.setattr(goal_engine, "_REPO_ROOT", root)
    monkeypatch.setattr(state_store, "_REPO_ROOT", root)
    monkeypatch.setattr(release_gate, "ReleasePromotionManager", lambda: ReleasePromotionManager(output_root=root))
    monkeypatch.setattr(ReleasePromotionManager, "execute_smoke_tests", lambda _: {"all_passed": True})
    # A stopped clock: the measured run time is always 0.0, so no written number depends on how fast the run was.
    monkeypatch.setattr(factory, "time", SimpleNamespace(perf_counter=lambda: 0.0))
    step = SimpleNamespace(execute=lambda task, context=None: AgentResult(task.agent_id, task.task_id, "PASS"))
    report = factory.AutonomousExecutionEngine(agents=SimpleNamespace(get_agent=lambda _: step)).run_goal()
    assert report.verdict == "RELEASE_READY_FOR_APPROVAL"
    return {p.relative_to(root).as_posix(): p.read_text(encoding="utf-8") for p in root.rglob("*") if p.is_file()}


def test_unused_autonomous_state_copies_are_deleted():
    for name in ("project-state.json", "reconciliation-state.json", "reconciliation-analysis.json"):
        assert not (AUTONOMOUS / name).exists(), name
    assert not (REPO_ROOT / ".qa" / "autonomous-project-state.json").exists()
    assert not (REPO_ROOT / "backend" / "main.py").exists()


def test_no_run_record_is_tracked():
    """Reads git's index, so a record staged for commit is found and a local run's own files are not."""
    assert _git("ls-files", "--", ".qa/quarantine.json") == [".qa/quarantine.json"]
    assert _git("ls-files", "--", ".qa/autonomous", ".qa/goals", RELEASE_REPORT) == []


def test_every_file_of_a_new_run_is_git_ignored(new_run):
    assert {
        ".qa/autonomous/state.json",
        ".qa/autonomous/pr_release_manifest.json",
        ".qa/autonomous/goals/GOAL-AUTO-001.json",
        ".qa/goals/GOAL-AUTO-001.json",
        RELEASE_REPORT,
    } < set(new_run)
    assert any(name.startswith(".qa/autonomous/runs/RUN-FACTORY-") for name in new_run)
    assert sorted(_ignored(list(new_run))) == sorted(new_run)


def test_ignore_rules_cover_run_records_only():
    others = [
        ".qa/autonomous/other.json",
        ".qa/autonomous/goals/other.json",
        ".qa/autonomous/runs/other.json",
        ".qa/goals/other.json",
        ".qa/quarantine.json",
        "reports/other.md",
    ]
    assert _ignored(others) == []


def test_new_run_evidence_paths_exist(new_run):
    (record,) = [json.loads(text) for name, text in new_run.items() if "/runs/" in name]
    paths = record["final_release_report"]["evidence_locations"]
    assert paths
    assert [p for p in paths if p not in new_run] == []


def test_new_run_records_claim_no_compliance_and_no_fixed_score(new_run):
    for name, text in new_run.items():
        for claim in ('"pci_dss": "100%"', "100% compliance", "PCI DSS Compliance", '"status": "SECURE"'):
            assert claim not in text, (name, claim)
        # 0.92 is a score that was once written without a measurement. The digit check keeps timestamps out.
        assert not re.search(r"(?<!\d)0\.92", text), name
