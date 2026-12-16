"""N4: pre-commit hooks exist and every hook repo is pinned.

Parsed line by line (CI has no PyYAML). A rev that is a branch name, or any
rev that is not a full commit SHA, can change under us, the same supply-chain
risk qa-engine/action_pins.py guards against for GitHub Actions.
"""

from __future__ import annotations

import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
CONFIG = REPO_ROOT / ".pre-commit-config.yaml"

REPO_RE = re.compile(r"^\s*-\s+repo:\s*(?P<repo>\S+)")
REV_RE = re.compile(r"^\s*rev:\s*(?P<rev>[^\s#]+)\s*(?P<comment>#.*)?$")
HOOK_ID_RE = re.compile(r"^\s*-\s+id:\s*(?P<id>\S+)")
SHA_RE = re.compile(r"^[0-9a-f]{40}$")
FROZEN_RE = re.compile(r"^#\s*frozen:\s*v?\d+(\.\d+)*")
BRANCHES = {"main", "master", "head", "develop", "trunk", "latest"}


def _repos(text: str) -> list[dict]:
    repos: list[dict] = []
    for line in text.splitlines():
        if m := REPO_RE.match(line):
            repos.append({"repo": m.group("repo"), "rev": None, "comment": "", "hooks": []})
        elif repos and (m := REV_RE.match(line)):
            repos[-1]["rev"] = m.group("rev").strip("'\"")
            repos[-1]["comment"] = (m.group("comment") or "").strip()
        elif repos and (m := HOOK_ID_RE.match(line)):
            repos[-1]["hooks"].append(m.group("id"))
    return repos


def _pin_problems(repos: list[dict]) -> list[str]:
    problems = []
    for r in repos:
        if r["repo"] in ("local", "meta"):
            continue
        rev = r["rev"]
        if not rev:
            problems.append(f"{r['repo']}: no rev")
        elif rev.lower() in BRANCHES:
            problems.append(f"{r['repo']}: rev {rev!r} is a branch")
        elif not SHA_RE.match(rev):
            problems.append(f"{r['repo']}: rev {rev!r} is not a 40-character commit SHA")
        elif not FROZEN_RE.match(r["comment"]):
            problems.append(f"{r['repo']}: missing '# frozen: vX.Y.Z' comment")
    return problems


def test_every_hook_repo_is_pinned_to_a_commit_sha():
    repos = _repos(CONFIG.read_text(encoding="utf-8"))
    assert [r for r in repos if r["repo"] != "local"], "no hook repos found"
    assert _pin_problems(repos) == []


def test_expected_hooks_are_configured():
    hooks = {h for r in _repos(CONFIG.read_text(encoding="utf-8")) for h in r["hooks"]}
    expected = {
        "trailing-whitespace",
        "end-of-file-fixer",
        "check-merge-conflict",
        "ruff-check",
        "ruff-format",
        "gitleaks",
        "action-pins",
    }
    assert expected <= hooks, f"missing hooks: {sorted(expected - hooks)}"


def test_pin_check_flags_branches_and_tags():
    sample = (
        "repos:\n"
        "  - repo: https://example.com/a\n    rev: main\n"
        "  - repo: https://example.com/b\n    rev: master\n"
        "  - repo: https://example.com/c\n    rev: v1.2.3\n"
        "  - repo: https://example.com/d\n    rev: " + "a" * 40 + "\n"
        "  - repo: https://example.com/e\n    rev: " + "b" * 40 + "  # frozen: v1.0.0\n"
        "  - repo: local\n    hooks:\n      - id: x\n"
    )
    problems = _pin_problems(_repos(sample))
    assert len(problems) == 4
    assert any("'main' is a branch" in p for p in problems)
    assert any("'master' is a branch" in p for p in problems)
    assert any("'v1.2.3' is not a 40-character" in p for p in problems)
    assert any("example.com/d: missing" in p for p in problems)
