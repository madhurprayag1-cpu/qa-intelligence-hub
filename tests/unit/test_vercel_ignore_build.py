"""Vercel Ignored Build Step (scripts/vercel-ignore-build.sh).

Exit 0 skips a Vercel build, anything else builds. Only production (main) is
built on Vercel; every Preview (pull requests, dependabot branches) is
skipped because GitHub CI tests them and the Hobby plan counts every build.
A wrong skip of a production build would leave main undeployed, so every
value other than "preview" builds. These tests run the real script inside
throwaway git repositories.
"""

import json
import os
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "vercel-ignore-build.sh"
SKIP, BUILD = 0, 1


def _git_env() -> dict:
    env = {k: v for k, v in os.environ.items() if not k.startswith(("VERCEL", "GIT_", "QAH_"))}
    env.update(
        GIT_AUTHOR_NAME="t",
        GIT_AUTHOR_EMAIL="t@example.invalid",
        GIT_COMMITTER_NAME="t",
        GIT_COMMITTER_EMAIL="t@example.invalid",
        GIT_CONFIG_NOSYSTEM="1",
        HOME=os.environ.get("HOME", "/tmp"),
    )
    return env


def _git(repo: Path, *args: str) -> str:
    result = subprocess.run(["git", "-C", str(repo), *args], env=_git_env(), capture_output=True, text=True, check=True)
    return result.stdout.strip()


def _commit(repo: Path, path: str, content: str) -> None:
    target = repo / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
    _git(repo, "add", path)
    _git(repo, "commit", "-q", "-m", f"change {path}")


def _run(repo: Path, **env_extra: str) -> subprocess.CompletedProcess:
    env = _git_env()
    env.update(env_extra)
    return subprocess.run(["sh", str(SCRIPT)], cwd=repo, env=env, capture_output=True, text=True)


@pytest.fixture()
def repo(tmp_path: Path) -> Path:
    """main plus a feature branch that changes backend code (a deployable path)."""
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    _commit(repo, "backend/app.py", "v1\n")
    _git(repo, "checkout", "-q", "-b", "feature")
    _commit(repo, "backend/app.py", "v2\n")
    return repo


@pytest.mark.parametrize("ref", ["feature", "dependabot/npm_and_yarn/frontend/vite-7.0.0"], ids=["pr", "dependabot"])
def test_every_preview_build_is_skipped_even_when_backend_changed(repo, ref):
    result = _run(repo, VERCEL_ENV="preview", VERCEL_GIT_COMMIT_REF=ref)
    assert result.returncode == SKIP
    assert f"preview build of {ref} skipped" in result.stdout
    assert "only production (main) builds" in result.stdout


@pytest.mark.parametrize(
    "value", ["production", "Production", " production \n"], ids=["lower", "capitalised", "padded"]
)
def test_production_always_builds(repo, value):
    _git(repo, "checkout", "-q", "main")
    _commit(repo, "docs/notes.md", "docs only\n")  # no deployable change: still builds
    result = _run(repo, VERCEL_ENV=value, VERCEL_GIT_COMMIT_REF="main")
    assert result.returncode == BUILD
    assert "production build of main, building" in result.stdout


@pytest.mark.parametrize(
    "value", [None, "", "development", "staging"], ids=["unset", "empty", "development", "staging"]
)
def test_unset_or_unknown_environment_builds_to_be_safe(repo, value):
    extra = {} if value is None else {"VERCEL_ENV": value}
    result = _run(repo, **extra)
    assert result.returncode == BUILD
    assert "building to be safe" in result.stdout


def test_script_works_outside_a_git_repository(tmp_path):
    # The decision needs only VERCEL_ENV, so a missing or broken clone cannot flip it.
    assert _run(tmp_path, VERCEL_ENV="production").returncode == BUILD
    assert _run(tmp_path, VERCEL_ENV="preview").returncode == SKIP


def test_vercel_json_uses_the_script():
    config = json.loads((ROOT / "vercel.json").read_text(encoding="utf-8"))
    assert config["ignoreCommand"] == "sh scripts/vercel-ignore-build.sh"
    # Keep build creation off for every non-main branch; matching true wins.
    assert config["git"]["deploymentEnabled"] == {"**": False, "main": True}
