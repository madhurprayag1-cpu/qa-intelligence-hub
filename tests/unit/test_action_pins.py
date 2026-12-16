"""Unit tests for qa-engine/action_pins.py (GitHub Action SHA-pin gate)."""

from pathlib import Path

import pytest

from action_pins import check_line, main

SHA = "3d3c42e5aac5ba805825da76410c181273ba90b1"
REPO_ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize(
    "line",
    [
        f"      - uses: actions/checkout@{SHA} # v7.0.1",
        f"        uses: github/codeql-action/init@{SHA} # v4.39.6",
        "      - uses: ./.github/actions/local",
        "      - uses: docker://alpine@sha256:" + "a" * 64,
        "      - run: echo uses: actions/checkout@v7",
        "      - name: plain step",
    ],
)
def test_pinned_or_irrelevant_lines_pass(line):
    assert check_line("wf.yml", 1, line) == []


@pytest.mark.parametrize(
    ("line", "reason"),
    [
        ("      - uses: actions/checkout@v7", "full 40-character commit SHA"),
        ("      - uses: actions/checkout@main", "full 40-character commit SHA"),
        (f"      - uses: actions/checkout@{SHA[:7]} # v7", "full 40-character commit SHA"),
        (f"      - uses: actions/checkout@{SHA}", "version comment"),
        (f"      - uses: actions/checkout@{SHA} # latest", "version comment"),
        ("      - uses: actions/checkout", "missing @"),
        ("      - uses: docker://alpine:3.20", "sha256 digest"),
        ('      - "uses": actions/checkout@v7', "full 40-character commit SHA"),
        ("      - 'uses': actions/checkout@v7", "full 40-character commit SHA"),
    ],
)
def test_unpinned_lines_fail_with_reason(line, reason):
    violations = check_line("wf.yml", 3, line)
    assert len(violations) == 1
    assert reason in violations[0].reason
    assert violations[0].line == 3


def test_main_exit_codes(tmp_path):
    good = tmp_path / "good.yml"
    good.write_text(f"steps:\n  - uses: actions/checkout@{SHA} # v7.0.1\n", encoding="utf-8")
    bad = tmp_path / "bad.yaml"
    bad.write_text("steps:\n  - uses: actions/checkout@v7\n", encoding="utf-8")
    assert main([str(good)]) == 0
    assert main([str(tmp_path)]) == 1
    assert main([str(tmp_path / "missing")]) == 2


def test_repository_workflows_are_pinned():
    """Regression guard: every workflow in this repo stays SHA-pinned."""
    assert main([str(REPO_ROOT / ".github" / "workflows")]) == 0
