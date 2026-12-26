"""Unit tests for qa-engine/action_pins.py (GitHub Action SHA-pin gate)."""

from pathlib import Path

import pytest

from action_pins import check_checkouts, check_line, main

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
    good.write_text(
        f"steps:\n  - uses: actions/checkout@{SHA} # v7.0.1\n    with:\n      persist-credentials: false\n",
        encoding="utf-8",
    )
    bad = tmp_path / "bad.yaml"
    bad.write_text("steps:\n  - uses: actions/checkout@v7\n", encoding="utf-8")
    assert main([str(good)]) == 0
    assert main([str(tmp_path)]) == 1
    assert main([str(tmp_path / "missing")]) == 2


CHECKOUT = f"      - uses: actions/checkout@{SHA} # v7.0.1\n"
NEXT_STEP = "      - run: echo next\n"


@pytest.mark.parametrize(
    "step",
    [
        CHECKOUT + "        with:\n          persist-credentials: false\n",
        CHECKOUT + "        with:\n          persist-credentials: false # read only\n",
        CHECKOUT + "        with:\n          persist-credentials: 'false'\n",
        CHECKOUT + "        with:\n          persist-credentials: true # pushes the bot branch\n",
        CHECKOUT + "        if: always()\n        with:\n          # why\n\n          fetch-depth: 0\n"
        "          persist-credentials: false\n",
        "      - name: Checkout\n        with:\n          persist-credentials: false\n"
        f"        uses: actions/checkout@{SHA} # v7.0.1\n",
        "      - uses: actions/setup-python@v7\n",
    ],
    ids=["false", "false-comment", "quoted", "true-reason", "other-inputs", "with-before-uses", "not-a-checkout"],
)
def test_checkout_with_an_explicit_credentials_choice_passes(step):
    assert check_checkouts("wf.yml", (step + NEXT_STEP).splitlines()) == []


@pytest.mark.parametrize(
    ("step", "reason"),
    [
        (CHECKOUT, "must set persist-credentials"),
        (CHECKOUT + "        with:\n          fetch-depth: 0\n", "must set persist-credentials"),
        (CHECKOUT + "        with:\n          # persist-credentials: false\n", "must set persist-credentials"),
        # Outside `with:` the action never sees the key.
        (CHECKOUT + "        env:\n          persist-credentials: false\n", "must set persist-credentials"),
        # The value belongs to the next step, not to the checkout.
        (
            CHECKOUT + "      - uses: ./.github/actions/x\n        with:\n          persist-credentials: false\n",
            "must set persist-credentials",
        ),
        # A nested block of text is not an input.
        (
            CHECKOUT + "        with:\n          sparse-checkout: |\n            persist-credentials: false\n",
            "must set persist-credentials",
        ),
        (CHECKOUT + "        with:\n          persist-credentials: true\n", "needs a reason comment"),
        (CHECKOUT + "        with:\n          persist-credentials: true #\n", "needs a reason comment"),
        (CHECKOUT + "        with:\n          persist-credentials: ${{ inputs.keep }}\n", "must be true or false"),
        (CHECKOUT + "        with: { persist-credentials: false }\n", "must set persist-credentials"),
        (CHECKOUT.replace("actions/checkout", "Actions/Checkout"), "must set persist-credentials"),
        (CHECKOUT.replace("- uses:", "- name: Get code\n        uses:"), "must set persist-credentials"),
    ],
    ids=[
        "no-inputs",
        "other-input",
        "commented-out",
        "under-env",
        "next-step",
        "nested-text",
        "true-no-reason",
        "true-empty-comment",
        "expression",
        "flow-style",
        "other-case",
        "named-step",
    ],
)
def test_checkout_without_an_explicit_credentials_choice_fails(step, reason):
    violations = check_checkouts("wf.yml", (step + NEXT_STEP).splitlines())
    assert [reason in v.reason for v in violations] == [True], violations
    assert "checkout@" in violations[0].ref.lower()


def test_every_checkout_in_a_file_is_reported_and_fails_the_command(tmp_path, capsys):
    path = tmp_path / "wf.yml"
    path.write_text("jobs:\n  a:\n    steps:\n" + CHECKOUT + NEXT_STEP + CHECKOUT, encoding="utf-8")
    assert main([str(path)]) == 1
    out = capsys.readouterr().out
    assert f"{path}:4:" in out and f"{path}:6:" in out
    assert "2 problem(s)" in out


def test_repository_workflows_are_pinned():
    """Regression guard: every workflow in this repo stays SHA-pinned and every
    checkout says whether it keeps the token."""
    assert main([str(REPO_ROOT / ".github" / "workflows")]) == 0
