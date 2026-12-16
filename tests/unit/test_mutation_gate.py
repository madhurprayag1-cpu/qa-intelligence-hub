"""Unit tests for qa-engine/mutation_gate.py (mutmut staging, scoring, ratchet)."""

import json
import subprocess
from pathlib import Path

import pytest

import mutation_gate as mg

REPO = Path(__file__).resolve().parents[2]

POLICY = {
    "schema_version": 1,
    "source_roots": {"qa-engine": "src", "backend/app": "src/app"},
    "pythonpath": [".", "ai-engine"],
    "disable_mutation_types": ["string.wrap"],
    "ratchet_tolerance": 0.02,
    "tests": ["tests/unit/test_a.py"],
    "modules": {
        "qa-engine/gate.py": {"min_score": 0.5},
        "backend/app/core/auth.py": {"min_score": 0.6},
    },
}


def _policy_file(tmp_path, policy=None):
    path = tmp_path / "policy.json"
    path.write_text(json.dumps(policy or POLICY), encoding="utf-8")
    return path


def _meta(work, staged, codes):
    path = work / "mutants" / (staged + ".meta")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"exit_code_by_key": {f"m{i}": c for i, c in enumerate(codes)}}), encoding="utf-8")


def _scope(work, modules, scope="full"):
    work.mkdir(parents=True, exist_ok=True)
    (work / mg.SCOPE_FILE).write_text(json.dumps({"scope": scope, "modules": modules}), encoding="utf-8")


# ----------------------------------------------------------------------------- policy


def test_repository_policy_is_valid_and_every_module_exists():
    policy = mg.load_policy()
    for module in policy["modules"]:
        # Inside a mutmut work directory the module sits at its staged path.
        assert (REPO / module).is_file() or (REPO / mg.staged_path(module, policy)).is_file(), module
    for test in policy["tests"]:
        assert (REPO / test).exists(), test


@pytest.mark.parametrize(
    "change, message",
    [
        ({"schema_version": 2}, "schema_version"),
        ({"modules": {}}, "no modules"),
        ({"modules": {"qa-engine/gate.py": {"min_score": 1.5}}}, "between 0 and 1"),
        ({"modules": {"qa-engine/gate.py": {}}}, "between 0 and 1"),
        ({"modules": {"docs/x.py": {"min_score": 0.1}}}, "not under a configured source root"),
        ({"tests": []}, "no tests"),
    ],
)
def test_invalid_policy_is_rejected(tmp_path, change, message):
    with pytest.raises(mg.MutationGateError, match=message):
        mg.load_policy(_policy_file(tmp_path, {**POLICY, **change}))


def test_unreadable_policy_is_rejected(tmp_path):
    with pytest.raises(mg.MutationGateError, match="cannot read"):
        mg.load_policy(tmp_path / "missing.json")


def test_staged_path_prefers_the_longest_source_root():
    assert mg.staged_path("qa-engine/gate.py", POLICY) == "src/gate.py"
    assert mg.staged_path("backend/app/core/auth.py", POLICY) == "src/app/core/auth.py"
    with pytest.raises(mg.MutationGateError):
        mg.staged_path("backend/alembic/env.py", POLICY)


# ----------------------------------------------------------------------------- scope


def test_no_changed_files_means_full_scope():
    assert mg.select_scope(POLICY, None) == ("full", list(POLICY["modules"]))


def test_diff_scope_keeps_only_changed_critical_modules():
    assert mg.select_scope(POLICY, ["backend/app/core/auth.py", "README.md", ""]) == (
        "diff",
        ["backend/app/core/auth.py"],
    )
    assert mg.select_scope(POLICY, ["README.md"]) == ("diff", [])


@pytest.mark.parametrize("trigger", [".qa/mutation-policy.json", "qa-engine/mutation_gate.py", "tests/unit/test_a.py"])
def test_changes_to_gate_policy_or_selected_tests_force_full_scope(trigger):
    assert mg.select_scope(POLICY, [trigger]) == ("full", list(POLICY["modules"]))


# ----------------------------------------------------------------------------- stage


def _git_repo(tmp_path):
    repo = tmp_path / "repo"
    files = {
        "qa-engine/gate.py": "X = 1\n",
        "backend/app/core/auth.py": "Y = 2\n",
        "backend/alembic.ini": "[alembic]\n",
        "tests/unit/test_a.py": "def test_a():\n    pass\n",
        "pytest.ini": "[pytest]\npythonpath = . backend qa-engine\ntestpaths = tests\n",
        "docs/readme.md": "docs\n",
    }
    for rel, text in files.items():
        (repo / rel).parent.mkdir(parents=True, exist_ok=True)
        (repo / rel).write_text(text, encoding="utf-8")
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    return repo


def test_stage_moves_source_roots_under_src_and_writes_mutmut_config(tmp_path):
    repo = _git_repo(tmp_path)
    work = tmp_path / "work"
    scope = mg.stage(repo, work, POLICY, None)

    assert scope == {"scope": "full", "modules": list(POLICY["modules"])}
    assert (work / "src/gate.py").read_text() == "X = 1\n"
    assert (work / "src/app/core/auth.py").read_text() == "Y = 2\n"
    assert not (work / "qa-engine").exists()
    assert not (work / "backend/app").exists()
    assert (work / "backend/alembic.ini").is_file()
    assert "pythonpath = . ai-engine" in (work / "pytest.ini").read_text()
    assert "testpaths = tests" in (work / "pytest.ini").read_text()

    cfg = (work / "setup.cfg").read_text()
    assert "source_paths = src\n" in cfg
    assert "only_mutate =\n    src/gate.py\n    src/app/core/auth.py\n" in cfg
    assert "also_copy =\n    backend\n    docs\n    pytest.ini\n" in cfg
    assert "pytest_add_cli_args_test_selection =\n    tests/unit/test_a.py\n" in cfg
    assert "disable_mutation_types =\n    string.wrap\n" in cfg
    assert "mutants_dir = mutants\n" in cfg
    assert json.loads((work / mg.SCOPE_FILE).read_text()) == scope


def test_stage_with_no_changed_critical_module_only_writes_the_scope(tmp_path):
    repo = _git_repo(tmp_path)
    work = tmp_path / "work"
    assert mg.stage(repo, work, POLICY, ["docs/readme.md"]) == {"scope": "diff", "modules": []}
    assert sorted(p.name for p in work.iterdir()) == [mg.SCOPE_FILE]


def test_stage_refuses_a_non_empty_work_directory(tmp_path):
    work = tmp_path / "work"
    work.mkdir()
    (work / "leftover").write_text("x")
    with pytest.raises(mg.MutationGateError, match="not empty"):
        mg.stage(_git_repo(tmp_path), work, POLICY, None)


# ----------------------------------------------------------------------------- report


def test_score_counts_killed_and_timeouts_over_everything_but_skipped():
    assert mg.score_counts({"killed": 6, "timeout": 2, "survived": 1, "no_tests": 1, "skipped": 5}) == 0.8
    assert mg.score_counts({"skipped": 3}) is None
    assert mg.score_counts({}) is None


def test_count_statuses_maps_mutmut_exit_codes():
    counts = mg.count_statuses(
        {"exit_code_by_key": {"a": 1, "b": 3, "c": 0, "d": 33, "e": 34, "f": 36, "g": None, "h": 99, "i": 37}}
    )
    assert counts == {
        "killed": 3,
        "survived": 1,
        "no_tests": 1,
        "skipped": 1,
        "timeout": 1,
        "not_checked": 1,
        "suspicious": 1,
    }


def test_report_passes_at_floor_and_fails_below_it(tmp_path):
    work = tmp_path / "work"
    _scope(work, list(POLICY["modules"]))
    _meta(work, "src/gate.py", [1, 0])  # 50% vs floor 50%
    _meta(work, "src/app/core/auth.py", [1, 0, 0, 33, 34])  # 25% vs floor 60%
    report = mg.build_report(work, POLICY)

    assert not report.passed
    assert [m.passed for m in report.modules] == [True, False]
    assert report.regressions == ["backend/app/core/auth.py: mutation score 25.0% is below its floor 60.0%"]
    assert report.errors == []
    assert report.score == pytest.approx(2 / 6)
    data = report.to_dict()
    assert data["modules"][1]["scored_mutants"] == 4


def test_report_fails_closed_on_missing_or_incomplete_results(tmp_path):
    work = tmp_path / "work"
    _scope(work, list(POLICY["modules"]))
    _meta(work, "src/gate.py", [1, None])
    report = mg.build_report(work, POLICY)
    assert not report.passed
    assert report.errors == [
        "qa-engine/gate.py: 1 mutants were not checked (run incomplete)",
        "backend/app/core/auth.py: no mutmut results (auth.py.meta missing)",
    ]


def test_report_flags_a_module_without_mutants(tmp_path):
    work = tmp_path / "work"
    _scope(work, ["qa-engine/gate.py"])
    _meta(work, "src/gate.py", [])
    report = mg.build_report(work, POLICY)
    assert not report.passed
    assert "no mutants generated" in report.errors[0]


def test_report_flags_unreadable_results(tmp_path):
    work = tmp_path / "work"
    _scope(work, ["qa-engine/gate.py"])
    (work / "mutants/src").mkdir(parents=True)
    (work / "mutants/src/gate.py.meta").write_text("{not json")
    assert "unreadable mutmut results" in mg.build_report(work, POLICY).errors[0]


def test_empty_diff_scope_passes_with_no_score(tmp_path):
    work = tmp_path / "work"
    _scope(work, [], scope="diff")
    report = mg.build_report(work, POLICY)
    assert report.passed and report.score is None and report.modules == []
    assert "no mutants were run" in mg.render_markdown(report)


def test_report_requires_a_staged_scope(tmp_path):
    with pytest.raises(mg.MutationGateError, match="run stage first"):
        mg.build_report(tmp_path, POLICY)


def test_report_rejects_scope_modules_outside_the_policy(tmp_path):
    _scope(tmp_path, ["qa-engine/other.py"])
    with pytest.raises(mg.MutationGateError, match="missing from the policy"):
        mg.build_report(tmp_path, POLICY)


def test_markdown_lists_modules_problems_and_ratchet_candidates(tmp_path):
    work = tmp_path / "work"
    _scope(work, list(POLICY["modules"]))
    _meta(work, "src/gate.py", [1] * 9 + [0])  # 90%: ratchet candidate
    _meta(work, "src/app/core/auth.py", [0])  # 0%: regression
    report = mg.build_report(work, POLICY)
    assert report.ratchet_candidates == ["qa-engine/gate.py"]
    text = mg.render_markdown(report)
    assert "### Mutation testing: FAILED (full scope, overall 81.8%)" in text
    assert "| `qa-engine/gate.py` | 90.0% | 50% | 9 | 1 | 0 | 0 | pass |" in text
    assert "| `backend/app/core/auth.py` | 0.0% | 60% | 0 | 1 | 0 | 0 | below floor |" in text
    assert "Floors can be raised for: `qa-engine/gate.py`" in text


# ----------------------------------------------------------------------------- ratchet


def test_ratchet_floor_subtracts_tolerance_and_rounds_down():
    assert mg.ratchet_floor(0.7368, 0.02) == 0.71
    assert mg.ratchet_floor(0.01, 0.02) == 0.0


def test_apply_ratchet_only_raises_floors(tmp_path):
    policy_path = _policy_file(tmp_path)
    raised = mg.apply_ratchet(
        policy_path,
        {
            "modules": [
                {"path": "qa-engine/gate.py", "score": 0.80, "error": None},  # 0.50 -> 0.78
                {"path": "backend/app/core/auth.py", "score": 0.30, "error": None},  # never lowered
                {"path": "qa-engine/unknown.py", "score": 0.99, "error": None},
                {"path": "qa-engine/gate.py", "score": None, "error": "missing"},
            ]
        },
    )
    assert raised == ["qa-engine/gate.py: 0.50 -> 0.78"]
    modules = json.loads(policy_path.read_text())["modules"]
    assert modules["qa-engine/gate.py"]["min_score"] == 0.78
    assert modules["backend/app/core/auth.py"]["min_score"] == 0.6


# ----------------------------------------------------------------------------- CLI


def test_cli_report_exit_codes_and_outputs(tmp_path):
    policy_path = _policy_file(tmp_path)
    work = tmp_path / "work"
    _scope(work, ["qa-engine/gate.py"])
    _meta(work, "src/gate.py", [1, 1])
    out_json, out_md = tmp_path / "r.json", tmp_path / "r.md"
    assert (
        mg.main(
            [
                "--policy",
                str(policy_path),
                "report",
                "--work",
                str(work),
                "--output-json",
                str(out_json),
                "--output-markdown",
                str(out_md),
            ]
        )
        == 0
    )
    assert json.loads(out_json.read_text())["passed"] is True
    assert "PASSED" in out_md.read_text()

    _meta(work, "src/gate.py", [0, 0])
    assert mg.main(["--policy", str(policy_path), "report", "--work", str(work)]) == 1


def test_cli_bad_input_exits_2(tmp_path, capsys):
    assert mg.main(["--policy", str(tmp_path / "none.json"), "report", "--work", str(tmp_path)]) == 2
    assert "mutation gate error" in capsys.readouterr().err


def test_cli_stage_and_ratchet(tmp_path, capsys):
    policy_path = _policy_file(tmp_path)
    changed = tmp_path / "changed.txt"
    changed.write_text("README.md\n")
    assert (
        mg.main(
            [
                "--policy",
                str(policy_path),
                "stage",
                "--repo",
                str(_git_repo(tmp_path)),
                "--work",
                str(tmp_path / "w"),
                "--changed-files",
                str(changed),
            ]
        )
        == 0
    )
    assert json.loads(capsys.readouterr().out) == {"scope": "diff", "modules": []}

    report = tmp_path / "report.json"
    report.write_text(json.dumps({"modules": [{"path": "qa-engine/gate.py", "score": 0.4, "error": None}]}))
    assert mg.main(["--policy", str(policy_path), "ratchet", "--report", str(report)]) == 0
    assert "No floor raised." in capsys.readouterr().out
