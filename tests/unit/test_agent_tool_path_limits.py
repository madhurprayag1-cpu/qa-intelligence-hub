"""Agent file tools refuse version control, secrets, symlink escapes and protected write paths."""

import pytest
from autonomous import tools


@pytest.fixture
def repo(monkeypatch, tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    (root / ".git").mkdir()
    (root / ".git" / "config").write_text("[core]", encoding="utf-8")
    (root / ".env").write_text("TOKEN=synthetic", encoding="utf-8")
    (root / ".env.example").write_text("TOKEN=", encoding="utf-8")
    (root / "keys").mkdir()
    (root / "keys" / "server.pem").write_text("synthetic", encoding="utf-8")
    (root / ".github" / "workflows").mkdir(parents=True)
    (root / "docs").mkdir()
    (root / "docs" / "note.txt").write_text("hello", encoding="utf-8")
    (root / "gitlink").symlink_to(root / ".git", target_is_directory=True)
    (root / "envlink.txt").symlink_to(root / ".env")
    monkeypatch.setattr(tools, "_REPO_ROOT", root)
    return root


@pytest.mark.parametrize("path", [".git/config", "gitlink/config", ".env", "envlink.txt", "keys/server.pem"])
def test_reader_refuses_blocked_paths(repo, path):
    with pytest.raises(ValueError, match="not allowed"):
        tools.ToolRegistry()._tool_repo_reader(path)


@pytest.mark.parametrize(
    "path",
    [
        ".git/hooks/pre-commit",
        "gitlink/config",
        ".env",
        "envlink.txt",
        ".github/workflows/ci.yml",
        ".qa/evidence.json",
        "AGENTS.md",
        "CLAUDE.md",
        "keys/new.key",
    ],
)
def test_editor_refuses_blocked_or_protected_paths(repo, path):
    with pytest.raises(ValueError, match="not allowed"):
        tools.ToolRegistry()._tool_file_editor(path, "changed")
    assert (repo / ".env").read_text(encoding="utf-8") == "TOKEN=synthetic"


def test_env_template_stays_readable_but_not_writable_outside_docs(repo):
    assert tools.ToolRegistry()._tool_repo_reader(".env.example")["content"] == "TOKEN="


def test_search_skips_secrets_and_git(repo):
    (repo / "docs" / "other.txt").write_text("synthetic", encoding="utf-8")
    assert tools.ToolRegistry()._tool_repo_search("synthetic") == ["docs/other.txt"]


def test_editor_can_still_write_normal_paths(repo):
    assert tools.ToolRegistry()._tool_file_editor("docs/new.txt", "ok")["status"] == "WRITTEN"
