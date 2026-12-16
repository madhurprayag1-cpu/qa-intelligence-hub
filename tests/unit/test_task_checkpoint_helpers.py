"""Unit tests for the helpers split out of task_checkpoint (S22): milestone selection,
CI evidence collection, checkpoint items and CLI mode helpers."""

import argparse
import json
import subprocess
from pathlib import Path

import pytest

import task_checkpoint
from quality_gate import PRESET_POLICIES, QualityGateInput
from task_checkpoint import (
    CI_REPORT_SPECS,
    CheckpointItem,
    _EvidenceAssessment,
    _assess_required_evidence,
    _canonical_status,
    _ci_preflight,
    _ci_scoped_blocker,
    _contract_item,
    _frontend_build_passed,
    _gate_summary_passed,
    _git_item,
    _lifecycle_status,
    _lint_item,
    _locate_ci_report,
    _milestone_eligibility,
    _playwright_item,
    _prerequisite_blocker,
    _rag_item,
    _read_git_state,
    _recorded_blockers,
    _split_csv,
    _test_items,
    build_arg_parser,
    parse_job_results,
    select_next_milestone,
)

REQUIRED = ["a", "b", "git_clean_status"]


def _raise_os(*args, **kwargs):
    raise OSError("git missing")


# ------------------------------------------------------------------ milestone selection
def test_ci_scoped_blocker_rewrites_drops_and_keeps():
    assert _ci_scoped_blocker(7) == 7
    assert _ci_scoped_blocker("Pre-existing untracked local files prevent a clean-working-tree checkpoint") is None
    assert (
        _ci_scoped_blocker("Fresh full release validation and deployment-revision verification pending")
        == "Independent production deployment and serving-revision verification remain unverified."
    )
    assert _ci_scoped_blocker("other") == "other"


def test_recorded_blockers_scope_and_bad_types():
    state = {"blockers": ["Pre-existing untracked local files prevent a clean-working-tree checkpoint", "x"]}
    assert _recorded_blockers(state, "local") == state["blockers"]
    assert _recorded_blockers(state, "ci") == ["x"]
    assert _recorded_blockers({"blockers": "not a list"}, "ci") == []
    assert _recorded_blockers({}, "local") == []


def test_prerequisite_blocker():
    roadmap = "## Phase A\n* **Checkpoint**: Phase A COMPLETE.\n## Phase B\n* **Checkpoint**: open.\n"
    assert _prerequisite_blocker(roadmap, ["Phase A"]) is None
    assert "not verifiably marked complete" in _prerequisite_blocker(roadmap, ["Phase B"])
    assert "absent from canonical roadmap" in _prerequisite_blocker(roadmap, ["Phase Z"])
    assert "absent from canonical roadmap" in _prerequisite_blocker(roadmap, [])


def test_assess_required_evidence_grades_each_item():
    blockers = []
    evidence = {
        "a": {"status": "PASSED", "revision": "r1"},
        "b": {"status": "FAILED", "revision": "r1"},
        "git_clean_status": {"status": "PASSED", "revision": "old"},
    }
    result = _assess_required_evidence(REQUIRED, evidence, "r1", "local", [], blockers)
    assert result.results == {"a": "PASSED", "b": "FAILED", "git_clean_status": "STALE"}
    assert (result.failed, result.stale, result.missing) == (["b"], ["git_clean_status"], [])
    assert blockers == ["Required evidence failed: b."]


def test_assess_required_evidence_missing_and_unverified():
    result = _assess_required_evidence(["a", "b"], {"b": {"status": "PENDING", "revision": "r"}}, "r", "local", [], [])
    assert result.results == {"a": "MISSING", "b": "UNVERIFIED"}
    assert result.missing == ["a", "b"]


def test_assess_required_evidence_dirty_worktree_fails_clean_evidence_only_locally():
    evidence = {"git_clean_status": {"status": "PASSED", "revision": "r"}}
    blockers = []
    local = _assess_required_evidence(["git_clean_status"], evidence, "r", "local", [" M x.py"], blockers)
    assert local.results == {"git_clean_status": "FAILED"}
    assert "Working tree contains unapproved changes" in blockers[0]
    ci = _assess_required_evidence(["git_clean_status"], evidence, "r", "ci", [" M x.py"], [])
    assert ci.results == {"git_clean_status": "PASSED"}


def test_canonical_status_unknown_becomes_stale():
    blockers = []
    assert _canonical_status({"current_milestone_status": "WEIRD"}, blockers) == "STALE/UNVERIFIED"
    assert blockers == ["Checkpoint milestone status is not a recognized canonical state."]
    assert _canonical_status({}, []) == "NOT_STARTED"


@pytest.mark.parametrize(
    "status, assessment, blockers, expected",
    [
        ("FAILED", _EvidenceAssessment(results={"a": "PASSED"}), [], "FAILED"),
        ("NOT_STARTED", _EvidenceAssessment(results={"a": "FAILED"}, failed=["a"]), [], "FAILED"),
        ("BLOCKED", _EvidenceAssessment(results={"a": "PASSED"}), [], "BLOCKED"),
        ("NOT_STARTED", _EvidenceAssessment(results={"a": "STALE"}, stale=["a"]), [], "STALE/UNVERIFIED"),
        ("NOT_STARTED", _EvidenceAssessment(results={"a": "MISSING"}, missing=["a"]), [], "BLOCKED"),
        ("PASSED", _EvidenceAssessment(results={"a": "PASSED"}), [], "PASSED"),
        ("PASSED", _EvidenceAssessment(results={"a": "PASSED"}), ["x"], "BLOCKED"),
        ("NOT_STARTED", _EvidenceAssessment(results={"a": "PASSED"}), [], "NOT_STARTED"),
    ],
)
def test_milestone_eligibility_first_match_wins(status, assessment, blockers, expected):
    assert _milestone_eligibility(status, ["a"], assessment, list(blockers)) == expected


def test_milestone_eligibility_adds_stale_and_missing_blockers():
    blockers = []
    _milestone_eligibility("NOT_STARTED", ["a"], _EvidenceAssessment(stale=["a"]), blockers)
    assert blockers == ["Evidence is stale for current revision: a."]
    blockers = []
    _milestone_eligibility("NOT_STARTED", ["a"], _EvidenceAssessment(missing=["a"]), blockers)
    assert blockers == ["Required evidence missing or unverified: a."]


def test_milestone_eligibility_without_required_evidence_is_blocked():
    assert _milestone_eligibility("NOT_STARTED", [], _EvidenceAssessment(), []) == "BLOCKED"


def test_read_git_state_unavailable(monkeypatch, tmp_path):
    monkeypatch.setattr("task_checkpoint.subprocess.run", _raise_os)
    revision, git_state, blocking = _read_git_state(tmp_path)
    assert revision is None
    assert git_state == {"status": "UNVERIFIED", "revision": None, "changes": []}
    assert blocking == []


def test_select_next_milestone_without_git_blocks_instead_of_crashing(monkeypatch, tmp_path):
    """Regression: with git unavailable and revision-less clean-worktree evidence, the
    selector used to raise UnboundLocalError (blocking_changes was never set)."""
    (tmp_path / "docs").mkdir()
    (tmp_path / ".qa").mkdir()
    (tmp_path / "docs" / "ROADMAP.md").write_text(
        "## Phase A\n* **Checkpoint**: Phase A COMPLETE.\n\n## Phase B\n", encoding="utf-8"
    )
    config = json.loads((task_checkpoint._REPO_ROOT / ".qa" / "task-checkpoint.json").read_text(encoding="utf-8"))
    config["current_state"] = {
        "current_milestone": "Phase B",
        "current_milestone_status": "NOT_STARTED",
        "last_completed_milestone": "Phase A",
        "blockers": [],
    }
    config["required_evidence"] = ["git_clean_status"]
    (tmp_path / ".qa" / "task-checkpoint.json").write_text(json.dumps(config), encoding="utf-8")
    monkeypatch.setattr("task_checkpoint.subprocess.run", _raise_os)

    result = select_next_milestone(
        repo_root=tmp_path, evidence={"git_clean_status": {"status": "PASSED", "revision": None}}
    )

    assert result["eligible"] is False
    assert result["eligibility"] == "BLOCKED"
    assert "Git revision/worktree status could not be verified." in result["blockers"]


# ------------------------------------------------------------------ CI evidence
class _Rev:
    returncode = 0
    stdout = "abc\n"


@pytest.mark.parametrize(
    "jobs, revision, clean, status, blocker",
    [
        ({"backend": "success"}, "abc", True, "BLOCKED", "CI job results missing: e2e, frontend"),
        (
            {"backend": "success", "frontend": "success", "e2e": "success"},
            "zzz",
            True,
            "STALE/UNVERIFIED",
            "CI evidence revision does not match checked-out HEAD.",
        ),
        (
            {"backend": "success", "frontend": "failure", "e2e": "success"},
            "abc",
            True,
            "FAILED",
            "Required CI jobs did not succeed: frontend",
        ),
        (
            {"backend": "success", "frontend": "success", "e2e": "success"},
            "abc",
            None,
            "BLOCKED",
            "CI checkout cleanliness was not explicitly verified.",
        ),
    ],
)
def test_ci_preflight_early_results(monkeypatch, tmp_path, jobs, revision, clean, status, blocker):
    monkeypatch.setattr("task_checkpoint.subprocess.run", lambda *a, **k: _Rev())
    early, current = _ci_preflight(tmp_path, revision, jobs, clean)
    assert current is None
    assert early["status"] == status
    assert early["blockers"] == [blocker]
    assert early["evidence"] == {}


def test_ci_preflight_ok_returns_head(monkeypatch, tmp_path):
    monkeypatch.setattr("task_checkpoint.subprocess.run", lambda *a, **k: _Rev())
    jobs = {"backend": "success", "frontend": "success", "e2e": "success"}
    assert _ci_preflight(tmp_path, "abc", jobs, True) == (None, "abc")


def test_ci_preflight_git_error(monkeypatch, tmp_path):
    def fail(*a, **k):
        raise subprocess.CalledProcessError(128, "git")

    monkeypatch.setattr("task_checkpoint.subprocess.run", fail)
    early, _ = _ci_preflight(tmp_path, "abc", {"backend": "s", "frontend": "s", "e2e": "s"}, True)
    assert early["status"] == "BLOCKED"
    assert early["blockers"][0].startswith("Unable to verify checked-out revision:")


def test_ci_report_specs_cover_required_reports():
    assert set(CI_REPORT_SPECS) == {
        "pytest_report_xml",
        "security_dast_report",
        "quality_gate_summary_md",
        "playwright_report_json",
        "e2e_quality_gate_summary_md",
        "frontend_build",
    }


def _dist(root: Path, *parts: str, index: bool = True) -> Path:
    d = root.joinpath(*parts)
    d.mkdir(parents=True)
    (d / ("index.html" if index else "app.js")).write_text("x", encoding="utf-8")
    return d


def test_frontend_build_direct_and_nested(tmp_path):
    _dist(tmp_path, "direct", "dist")
    assert _frontend_build_passed(tmp_path / "direct", tmp_path / "direct" / "dist", []) is True
    _dist(tmp_path, "nested", "x", "dist", index=False)
    assert _frontend_build_passed(tmp_path / "nested", tmp_path / "nested" / "dist", []) is True


def test_frontend_build_ambiguous_or_missing(tmp_path):
    _dist(tmp_path, "two", "a", "dist")
    _dist(tmp_path, "two", "b", "dist")
    blockers = []
    assert _frontend_build_passed(tmp_path / "two", tmp_path / "two" / "dist", blockers) is False
    assert blockers == ["Frontend build evidence is ambiguous across multiple dist/index.html outputs."]
    blockers = []
    assert _frontend_build_passed(tmp_path / "none", tmp_path / "none" / "dist", blockers) is False
    assert blockers == ["Frontend build output missing, empty, or ambiguous."]


def test_locate_ci_report(tmp_path):
    (tmp_path / "job" / "sub").mkdir(parents=True)
    nested = tmp_path / "job" / "sub" / "r.json"
    nested.write_text("{}", encoding="utf-8")
    assert _locate_ci_report(tmp_path / "job", "r.json", []) == nested

    (tmp_path / "job" / "sub2").mkdir()
    (tmp_path / "job" / "sub2" / "r.json").write_text("{}", encoding="utf-8")
    blockers = []
    assert _locate_ci_report(tmp_path / "job", "r.json", blockers) is None
    assert blockers == ["Required CI report path is ambiguous: r.json."]

    (tmp_path / "job" / "empty.md").write_text("", encoding="utf-8")
    blockers = []
    assert _locate_ci_report(tmp_path / "job", "empty.md", blockers) is None
    assert blockers == ["Required CI report missing or empty: empty.md."]


def test_gate_summary_passed():
    ok = "**APPROVED**\nAll quality gate invariants satisfied\n*Evaluated at `t`*"
    assert _gate_summary_passed(ok) is True
    assert _gate_summary_passed(ok + "\n**BLOCKED**") is False
    assert _gate_summary_passed("**APPROVED**") is False


# ------------------------------------------------------------------ checkpoint items
def test_test_items():
    tests_item, reg_item = _test_items(QualityGateInput(total_tests=3, passed_tests=3))
    assert (tests_item.status, tests_item.detail) == ("PASSED", "3/3 passed")
    assert (reg_item.status, reg_item.detail) == ("PASSED", "100% hermetic pass")
    tests_item, reg_item = _test_items(QualityGateInput(total_tests=3, passed_tests=2, failed_tests=1))
    assert (tests_item.status, reg_item.detail) == ("FAILED", "1 failure(s)")
    assert _test_items(QualityGateInput())[0].status == "FAILED"


def test_playwright_item():
    assert _playwright_item(False, None) == CheckpointItem("Playwright", "SKIPPED", "UI unaffected")
    assert _playwright_item(True, None) == CheckpointItem("Playwright", "PASSED", "Verified")
    bad = QualityGateInput(total_tests=2, passed_tests=1, failed_tests=1)
    assert _playwright_item(True, bad) == CheckpointItem("Playwright", "FAILED", "1/2 passed")


def test_lint_and_contract_items():
    assert _lint_item(False, False).status == "SKIPPED"
    assert _lint_item(True, None) == CheckpointItem("Lint", "PASSED", "0 errors")
    assert _lint_item(True, False) == CheckpointItem("Lint", "FAILED", "Lint errors detected")
    assert _contract_item(True, None, QualityGateInput(contract_failures=1)).status == "FAILED"
    assert _contract_item(True, None, QualityGateInput()).status == "PASSED"
    assert _contract_item(False, False, QualityGateInput()).detail == "Endpoints unaffected"


def test_rag_item():
    policy = PRESET_POLICIES["PRODUCTION_STRICT"]
    assert _rag_item(False, QualityGateInput(), policy).status == "SKIPPED"
    assert _rag_item(True, QualityGateInput(), policy) == CheckpointItem("RAG", "PASSED", "Grounded")
    assert _rag_item(True, QualityGateInput(rag_groundedness_score=0.99), policy).detail == "Grounded (0.99)"
    assert _rag_item(True, QualityGateInput(rag_groundedness_score=0.1), policy).detail == "Hallucination"


class _Status:
    def __init__(self, rc, out):
        self.returncode, self.stdout = rc, out


@pytest.mark.parametrize(
    "fake, clean, detail",
    [
        (lambda *a, **k: _Status(0, ""), True, "Clean working tree"),
        (
            lambda *a, **k: _Status(0, "?? .qa/task-checkpoint-result.txt\n"),
            True,
            "Clean except approved local-only artifacts: .qa/task-checkpoint-result.txt",
        ),
        (lambda *a, **k: _Status(0, " M app.py\n"), False, "Git status reported unapproved changes"),
        (lambda *a, **k: _Status(1, ""), False, "Git status reported changes or returned a non-zero exit code"),
        (_raise_os, False, "Git status could not be evaluated: git missing"),
    ],
)
def test_git_item_probe(monkeypatch, fake, clean, detail):
    monkeypatch.setattr("task_checkpoint.subprocess.run", fake)
    item = _git_item(None)
    assert item.status == ("PASSED" if clean else "FAILED")
    assert item.detail == detail


def test_git_item_explicit_answer_skips_probe(monkeypatch):
    monkeypatch.setattr("task_checkpoint.subprocess.run", _raise_os)
    assert _git_item(True) == CheckpointItem("Git", "PASSED", "Clean working tree")
    assert _git_item(False) == CheckpointItem("Git", "FAILED", "Uncommitted changes or whitespace errors")


def test_lifecycle_status():
    ok, bad = CheckpointItem("a", "PASSED"), CheckpointItem("b", "FAILED")
    assert _lifecycle_status([ok, CheckpointItem("c", "SKIPPED")], []) == ("PASSED", "PASSED")
    assert _lifecycle_status([ok, bad], []) == ("FAILED", "FAILED")
    assert _lifecycle_status([ok], ["blocked"]) == ("BLOCKED", "FAILED")


# ------------------------------------------------------------------ CLI helpers
def test_parse_job_results():
    parser = argparse.ArgumentParser()
    assert parse_job_results("backend=success, e2e = failure", parser) == {"backend": "success", "e2e": "failure"}
    with pytest.raises(SystemExit):
        parse_job_results("backend", parser)


def test_split_csv():
    assert _split_csv(None) is None
    assert _split_csv("") is None
    assert _split_csv(" a, b,,") == ["a", "b"]


def test_checkpoint_parser_has_every_mode():
    args = build_arg_parser().parse_args(
        ["--ci-evidence-dir", "d", "--revision", "r", "--job-results", "x=y", "--ci-worktree-clean"]
    )
    assert (args.ci_evidence_dir, args.revision, args.ci_worktree_clean) == ("d", "r", True)
    assert build_arg_parser().parse_args(["--select-next"]).select_next is True
