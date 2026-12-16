"""The autonomous goal mirror and release PR manifest stay out of tracked files in tests.

Running the suite used to rewrite .qa/goals/GOAL-AUTO-001.json,
.qa/autonomous/pr_release_manifest.json and reports/RELEASE_PR_PROMOTION.md,
because GoalEngine always mirrored to the repository and
ReleasePromotionManager always wrote under the repository root. Each test
points _REPO_ROOT at a fake repository so a write there is caught.
"""

from pathlib import Path

import pytest

from autonomous import goal_engine, release_gate
from autonomous.goal_engine import GoalEngine
from autonomous.release_gate import ReleasePromotionManager, ReleasePromotionReport


@pytest.fixture
def fake_repo(monkeypatch, tmp_path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    monkeypatch.setattr(goal_engine, "_REPO_ROOT", root)
    monkeypatch.setattr(release_gate, "_REPO_ROOT", root)
    return root


def _files(root: Path) -> list[Path]:
    return sorted(p for p in root.rglob("*") if p.is_file())


def test_goal_engine_with_own_dir_writes_no_repository_mirror(fake_repo, tmp_path):
    goals = tmp_path / "goals"
    engine = GoalEngine(goals_dir=goals)
    goal = engine.create_goal_auto_001()
    engine.save_goal(goal)

    assert (goals / "GOAL-AUTO-001.json").is_file()
    assert _files(fake_repo) == []
    assert engine.load_goal("GOAL-AUTO-001").goal_id == "GOAL-AUTO-001"


def test_goal_engine_explicit_mirror_dir_is_used(fake_repo, tmp_path):
    engine = GoalEngine(goals_dir=tmp_path / "goals", mirror_dir=tmp_path / "mirror")
    engine.save_goal(engine.create_goal_auto_001())

    assert (tmp_path / "mirror" / "GOAL-AUTO-001.json").is_file()
    assert _files(fake_repo) == []


def test_goal_engine_default_still_mirrors_to_repository(fake_repo):
    engine = GoalEngine()
    engine.save_goal(engine.create_goal_auto_001())

    assert (fake_repo / ".qa" / "autonomous" / "goals" / "GOAL-AUTO-001.json").is_file()
    assert (fake_repo / ".qa" / "goals" / "GOAL-AUTO-001.json").is_file()


def _promote(manager: ReleasePromotionManager, tmp_path: Path) -> None:
    engine = GoalEngine(goals_dir=tmp_path / "goals")
    report = ReleasePromotionReport(
        lifecycle_state="PR_READY",
        approved=False,
        verdict="RELEASE_READY_FOR_APPROVAL",
        commit_sha="a" * 40,
        branch="feature",
        target_branch="main",
    )
    manager.promote_pull_request(report, engine.create_goal_auto_001(), "RUN-TEST")


def test_release_manager_output_root_keeps_repository_untouched(fake_repo, tmp_path):
    out = tmp_path / "out"
    _promote(ReleasePromotionManager(output_root=out), tmp_path)

    assert (out / "reports" / "RELEASE_PR_PROMOTION.md").is_file()
    assert (out / ".qa" / "autonomous" / "pr_release_manifest.json").is_file()
    assert _files(fake_repo) == []


def test_release_manager_default_writes_to_repository(fake_repo, tmp_path):
    _promote(ReleasePromotionManager(), tmp_path)

    assert (fake_repo / "reports" / "RELEASE_PR_PROMOTION.md").is_file()
    assert (fake_repo / ".qa" / "autonomous" / "pr_release_manifest.json").is_file()
