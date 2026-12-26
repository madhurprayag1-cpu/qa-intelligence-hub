"""Autonomous tool output must not carry the local user name (secrets audit, Dec 2026).

pytest and Playwright output tails are persisted under .qa/autonomous/, inside a
clone of a public repository. Before this fix they kept absolute paths such as
C:\\Users\\<name>\\qa-intelligence-hub, which published the local user name.
"""

from types import SimpleNamespace

import pytest

from autonomous import tools
from autonomous.contracts import AgentResult
from autonomous.state_store import StateStore
from autonomous.task_graph import TaskGraph, TaskNode
from autonomous.tools import _redact_local_paths


@pytest.mark.parametrize(
    "raw, expected",
    [
        (r"C:\Users\someone\qa-intelligence-hub\tests\x.py:1", r"~\qa-intelligence-hub\tests\x.py:1"),
        (r"c:/users/Some.One/proj/file.py", "~/proj/file.py"),
        ("/home/someone/qa-intelligence-hub/tests/x.py", "~/qa-intelligence-hub/tests/x.py"),
        ("/Users/someone/work/x.py", "~/work/x.py"),
        (r"C:\Users\Some One\repo\x.py", r"~\repo\x.py"),
        (r'"C:\\Users\\someone\\repo"', r'"~\\repo"'),
    ],
)
def test_home_directory_prefix_is_replaced(raw, expected):
    assert _redact_local_paths(raw) == expected


def test_repository_root_is_replaced_in_both_slash_styles(monkeypatch, tmp_path):
    root = tmp_path / "repo"
    monkeypatch.setattr(tools, "_REPO_ROOT", root)
    posix = str(root).replace("\\", "/")
    windows = str(root).replace("/", "\\")
    out = _redact_local_paths(f"{posix}/tests/a.py and {windows}\\tests\\b.py")
    assert str(tmp_path.name) not in out
    assert out.startswith("<repo>/tests/a.py")
    assert "<repo>\\tests\\b.py" in out


@pytest.mark.parametrize(
    "text",
    [
        "3 passed, 1 warning in 0.42s\nsee https://example.test/users/docs and tests/unit/x.py",
        "GET /users/123 returned 200",
        "tests/users/test_x.py and ab:/users/x",
    ],
)
def test_text_without_local_paths_is_unchanged(text):
    assert _redact_local_paths(text) == text


def test_repository_root_is_not_replaced_inside_a_longer_name(monkeypatch):
    monkeypatch.setattr(tools, "_REPO_ROOT", tools.Path("/app"))
    assert _redact_local_paths("/apple/x and /app/tests/y") == "/apple/x and <repo>/tests/y"


@pytest.mark.parametrize("runner", ["_tool_pytest_runner", "_tool_playwright_runner"])
def test_new_autonomous_state_has_no_user_home_path(monkeypatch, tmp_path, runner):
    """From the raw tool output to the saved state.json, the way a pipeline run writes it."""
    root = tmp_path / "repo"
    raw = SimpleNamespace(
        returncode=1,
        stdout="FAILED /home/someone/venv/x.py and C:\\Users\\someone\\repo\\y.py",
        stderr=f"at {root}/tests/z.py",
    )
    with monkeypatch.context() as patch:
        patch.setattr(tools, "_REPO_ROOT", root)
        patch.setattr(tools.subprocess, "run", lambda *args, **kwargs: raw)
        patch.setattr(tools, "run_with_process_tree_timeout", lambda *args, **kwargs: raw)
        result = getattr(tools.ToolRegistry(), runner)()

    graph = TaskGraph()
    graph.add_task(TaskNode("T1", "Tests", "", "TestAgent"))
    graph.mark_failed("T1", AgentResult("TestAgent", "T1", "FAIL", findings=[result]))
    store = StateStore(base_dir=tmp_path / "state")
    store.persist_state("GOAL", "T1", "TestAgent", "TESTS", graph.to_dict(), [], ["T1"], {}, [], "FAILED", "STOP", [])

    state = store.state_file.read_text(encoding="utf-8")
    assert "~/venv/x.py" in state and "<repo>/tests/z.py" in state
    assert tools._HOME_PREFIX.search(state) is None
    assert "someone" not in state and str(root) not in state


@pytest.mark.parametrize(
    ("home", "text", "expected"),
    [
        ("D:\\Profiles\\someone", "cache at D:\\Profiles\\someone\\AppData\\x.tmp", "cache at ~\\AppData\\x.tmp"),
        ("D:\\Profiles\\someone", "cache at d:/profiles/someone/x.tmp", "cache at ~/x.tmp"),
        ("/var/home/someone", "tmp /var/home/someone/.cache/pip ok", "tmp ~/.cache/pip ok"),
        ("/var/home/someone/", 'File "/var/home/someone/x.py"', 'File "~/x.py"'),
    ],
)
def test_runtime_home_in_a_nonstandard_layout_is_redacted(monkeypatch, home, text, expected):
    monkeypatch.setenv("HOME", home)
    monkeypatch.setenv("USERPROFILE", home)
    assert tools._redact_local_paths(text) == expected


def test_runtime_home_is_not_replaced_inside_a_longer_name(monkeypatch):
    monkeypatch.setenv("HOME", "/var/home/someone")
    monkeypatch.setenv("USERPROFILE", "/var/home/someone")
    assert tools._redact_local_paths("/var/home/someoneelse/x") == "/var/home/someoneelse/x"


@pytest.mark.parametrize("home", ["/", "C:\\", "/root", ""])
def test_shallow_runtime_home_does_not_blank_out_paths(monkeypatch, home):
    monkeypatch.setenv("HOME", home)
    monkeypatch.setenv("USERPROFILE", home)
    monkeypatch.setattr(tools.os.path, "expanduser", lambda _p: home)
    assert tools._redact_local_paths("/opt/app/x.py and /root/y") == "/opt/app/x.py and /root/y"
