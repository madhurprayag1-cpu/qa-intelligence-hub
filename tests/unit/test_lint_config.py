"""Lint, format and type-check config (roadmap P1-1, gap review M10).

Pins the agreed ruff.toml / mypy.ini values and checks that the Python lint
workflow runs ruff check, ruff format --check and mypy with pinned versions.
Plain-text checks on the workflow: CI's backend job has no PyYAML.
"""

from __future__ import annotations

import configparser
import re
import tomllib
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
RUFF = tomllib.loads((REPO_ROOT / "ruff.toml").read_text(encoding="utf-8"))
WORKFLOW = (REPO_ROOT / ".github" / "workflows" / "lint-python.yml").read_text(encoding="utf-8")

RUFF_VERSION = "0.17.7"
MYPY_VERSION = "1.18.2"


def _mypy() -> configparser.SectionProxy:
    parser = configparser.ConfigParser()
    parser.read(REPO_ROOT / "mypy.ini", encoding="utf-8")
    return parser["mypy"]


def _jobs(workflow_text: str) -> dict[str, str]:
    """Map each job id to its block of text (jobs are 2-space keys under jobs:)."""
    body = workflow_text.split("\njobs:\n", 1)[1]
    jobs: dict[str, str] = {}
    current = None
    for line in body.splitlines():
        match = re.match(r"^  ([A-Za-z0-9_-]+):\s*$", line)
        if match:
            current = match.group(1)
            jobs[current] = ""
        elif current is not None:
            jobs[current] += line + "\n"
    return jobs


# --- ruff.toml ----------------------------------------------------------------


def test_ruff_target_and_line_length():
    assert RUFF["target-version"] == "py313"
    assert RUFF["line-length"] == 120


def test_ruff_rule_selection_includes_blind_except():
    lint = RUFF["lint"]
    assert lint["select"] == ["E4", "E7", "E9", "F", "BLE"]
    # Only E402 stays ignored (sys.path setup before imports); the old
    # E741/F401/F541/F811/F841 ignores are gone.
    assert lint["ignore"] == ["E402"]
    assert lint["per-file-ignores"] == {"tests/**": ["BLE001"]}


def test_ruff_format_uses_defaults():
    assert RUFF["format"] == {}


# --- mypy.ini -----------------------------------------------------------------


def test_mypy_settings():
    mypy = _mypy()
    expected = {
        "python_version": "3.13",
        "files": "backend/app",
        "mypy_path": "backend",
        "ignore_missing_imports": "True",
        "warn_unused_ignores": "True",
        "warn_redundant_casts": "True",
        "no_implicit_optional": "True",
        "check_untyped_defs": "False",
        "explicit_package_bases": "True",
    }
    assert dict(mypy) == expected


# --- workflow -----------------------------------------------------------------


def test_workflow_has_read_only_permissions():
    assert re.search(r"^permissions:\n  contents: read\n", WORKFLOW, re.M)


def test_every_lint_job_has_a_short_timeout():
    jobs = _jobs(WORKFLOW)
    assert set(jobs) == {"ruff", "mypy"}
    for job, block in jobs.items():
        match = re.search(r"^    timeout-minutes: (\d+)$", block, re.M)
        assert match, f"job '{job}' has no timeout-minutes"
        assert int(match.group(1)) <= 15, f"job '{job}' timeout above 15 minutes"


def test_ruff_job_runs_check_and_format_check_with_pinned_ruff():
    ruff = _jobs(WORKFLOW)["ruff"]
    assert f"pip install ruff=={RUFF_VERSION}" in ruff
    assert re.search(r"run: ruff check\b.* \.$", ruff, re.M)
    assert re.search(r"run: ruff format --check\b.* \.$", ruff, re.M)


def test_mypy_job_installs_backend_requirements_and_pinned_mypy():
    mypy = _jobs(WORKFLOW)["mypy"]
    assert f"pip install -r backend/requirements.txt mypy=={MYPY_VERSION}" in mypy
    # Bare `mypy` reads files/settings from mypy.ini.
    assert re.search(r"^        run: mypy$", mypy, re.M)


def test_workflow_tool_installs_are_pinned():
    for line in re.findall(r"pip install [^\n]*", WORKFLOW):
        for token in line.split()[2:]:
            if token.startswith("-") or token.endswith(".txt"):
                continue
            assert re.fullmatch(r"[A-Za-z0-9_.\-]+==[0-9][^\s]*", token), f"unpinned install: {token}"


def test_ruff_config_comment_names_the_pinned_version():
    header = (REPO_ROOT / "ruff.toml").read_text(encoding="utf-8")
    assert f"ruff=={RUFF_VERSION}" in header
    assert f"mypy=={MYPY_VERSION}" in (REPO_ROOT / "mypy.ini").read_text(encoding="utf-8")
