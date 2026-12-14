"""Vercel Ignored Build Step (scripts/vercel-ignore-build.sh).

Exit 0 skips a Vercel build, anything else builds. A wrong skip ships a
Preview without the branch's code, so these tests run the real script against
throwaway git repositories, including a shallow clone like Vercel's.
"""

import json
import os
import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "vercel-ignore-build.sh"
SKIP, BUILD = 0, 1
OLD_LAST_COMMIT_ONLY = "git diff --quiet HEAD^ HEAD -- api backend frontend"


def _git_env() -> dict:
    env = {k: v for k, v in os.environ.items() if not k.startswith(("VERCEL", "GIT_", "QAH_"))}
    env.update(
        GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.invalid",
        GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.invalid",
        GIT_CONFIG_NOSYSTEM="1", HOME=os.environ.get("HOME", "/tmp"),
    )
    return env


def _git(repo: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(repo), *args], env=_git_env(), capture_output=True, text=True, check=True
    )
    return result.stdout.strip()


def _commit(repo: Path, path: str, content: str) -> str:
    target = repo / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
    _git(repo, "add", path)
    _git(repo, "commit", "-q", "-m", f"change {path}")
    return _git(repo, "rev-parse", "HEAD")


def _run(repo: Path, **env_extra: str) -> int:
    env = _git_env()
    env.update(env_extra)
    return subprocess.run(["sh", str(SCRIPT)], cwd=repo, env=env, capture_output=True, text=True).returncode


@pytest.fixture()
def upstream(tmp_path: Path) -> Path:
    """A 'GitHub' repository: main plus a branch whose LAST commit is docs-only."""
    repo = tmp_path / "upstream"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    _commit(repo, "backend/app.py", "v1\n")
    _commit(repo, "docs/notes.md", "v1\n")
    for i in range(3):  # main moves on after the branch point
        _commit(repo, f"docs/main-{i}.md", "x\n")
    _git(repo, "checkout", "-q", "-b", "feature", "HEAD~3")
    _commit(repo, "backend/app.py", "v2\n")  # earlier commit: deployable change
    _commit(repo, "docs/notes.md", "v2\n")  # last commit: docs only
    _git(repo, "checkout", "-q", "-b", "docs-only", "main~3")
    _commit(repo, "docs/notes.md", "v3\n")
    _commit(repo, "docs/more.md", "v3\n")
    _git(repo, "checkout", "-q", "main")
    return repo


def _clone(upstream: Path, tmp_path: Path, branch: str, depth: int | None = None) -> Path:
    dest = tmp_path / f"clone-{branch}-{depth}"
    args = ["clone", "-q", "--branch", branch]
    if depth:  # Vercel-style shallow, single-branch clone
        args += ["--depth", str(depth)]
    _git(tmp_path, *args, f"file://{upstream}", str(dest))
    return dest


def test_old_command_skipped_a_branch_whose_earlier_commit_changed_backend(upstream, tmp_path):
    # Reproduces the bug: only the last commit was diffed.
    clone = _clone(upstream, tmp_path, "feature")
    old = subprocess.run(OLD_LAST_COMMIT_ONLY, shell=True, cwd=clone, env=_git_env()).returncode
    assert old == SKIP


@pytest.mark.parametrize("depth", [None, 1])
def test_preview_builds_when_any_branch_commit_changed_a_deployable_path(upstream, tmp_path, depth):
    clone = _clone(upstream, tmp_path, "feature", depth)
    assert _run(clone, VERCEL_ENV="preview") == BUILD


@pytest.mark.parametrize("depth", [None, 1])
def test_preview_skips_when_branch_changed_only_non_deployable_paths(upstream, tmp_path, depth):
    clone = _clone(upstream, tmp_path, "docs-only", depth)
    assert _run(clone, VERCEL_ENV="preview") == SKIP


def test_production_always_builds(upstream, tmp_path):
    clone = _clone(upstream, tmp_path, "docs-only")
    assert _run(clone, VERCEL_ENV="production") == BUILD


def test_no_remote_and_no_previous_deploy_builds(upstream, tmp_path):
    clone = _clone(upstream, tmp_path, "docs-only")
    _git(clone, "remote", "remove", "origin")
    assert _run(clone, VERCEL_ENV="preview") == BUILD


def test_unreachable_remote_falls_back_to_previous_deployed_sha(upstream, tmp_path):
    clone = _clone(upstream, tmp_path, "feature")
    _git(clone, "remote", "set-url", "origin", f"file://{tmp_path}/missing")
    since_backend_change = _git(clone, "rev-parse", "HEAD~1")
    before_backend_change = _git(clone, "rev-parse", "HEAD~2")
    assert _run(clone, VERCEL_ENV="preview", VERCEL_GIT_PREVIOUS_SHA=since_backend_change) == SKIP
    assert _run(clone, VERCEL_ENV="preview", VERCEL_GIT_PREVIOUS_SHA=before_backend_change) == BUILD


def test_unknown_previous_sha_builds(upstream, tmp_path):
    clone = _clone(upstream, tmp_path, "docs-only")
    _git(clone, "remote", "remove", "origin")
    assert _run(clone, VERCEL_ENV="preview", VERCEL_GIT_PREVIOUS_SHA="0" * 40) == BUILD


def test_vercel_json_uses_the_script_and_watches_every_deployed_directory():
    config = json.loads((ROOT / "vercel.json").read_text(encoding="utf-8"))
    assert config["ignoreCommand"] == "sh scripts/vercel-ignore-build.sh"
    script = SCRIPT.read_text(encoding="utf-8")
    watched = set(re.search(r'^DEPLOYABLE_PATHS="([^"]+)"', script, re.M).group(1).split())
    include = config["functions"]["api/index.py"]["includeFiles"]
    shipped = set(re.search(r"\{([^}]+)\}", include).group(1).split(","))
    assert shipped <= watched
    assert {"api", "frontend", "vercel.json", "requirements.txt"} <= watched
