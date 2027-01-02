"""The README states only facts that the repository can prove.

- The test numbers equal the table for the CI run that the README names. The
  table is on the archive page, because .qa/evidence moves to a newer run every
  week and the README keeps its dated numbers until someone edits them.
- Every path, module and npm script in a shell block exists.
- The start lines are the ones quickstart-check.yml runs, also in AGENTS.md.
- "DAST" is used only for the OWASP ZAP scan, and a few claims the code does
  not support stay out.

To move the README to a newer run, replace the table on the archive page and
edit "Test results": a failing assertion shows the text it expects.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
README = (ROOT / "README.md").read_text(encoding="utf-8")
AGENTS = (ROOT / "AGENTS.md").read_text(encoding="utf-8")
QUICKSTART = (ROOT / ".github" / "workflows" / "quickstart-check.yml").read_text(encoding="utf-8")
RECORD_PAGE = (ROOT / "docs" / "archive" / "README_EVIDENCE_HISTORY.md").read_text(encoding="utf-8")
RECORD_SECTION = RECORD_PAGE.split("\n## Record behind the README numbers\n", 1)[1].split("\n## ", 1)[0]

BACKEND_START = """cd backend
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
export PYTHONPATH=.:..:../qa-engine:../ai-engine
alembic upgrade head
python -m app.db.init_db
uvicorn app.main:app --reload --port 8000
"""
FRONTEND_START = """cd frontend
npm ci
npm run dev
"""
COMPOSE_START = "docker compose -f docker/compose.portfolio.yaml up --build --wait\n"

# Claims the code does not support, whatever the capitals.
UNSUPPORTED = ("fastmcp", "self-healing", "autonomous", "compliant", "compliance", "no core change", "ai-generated")


def counted(fact: str) -> int:
    """A value from the table under the record."""
    match = re.search(rf"^\| {re.escape(fact)} \| (\d+) \|", RECORD_SECTION, re.M)
    assert match, f"no row {fact!r} under the record"
    return int(match.group(1))


def shell_blocks(text: str) -> list[str]:
    return re.findall(r"^```(?:bash|sh|powershell)\n(.*?)^```", text, re.M | re.S)


def missing_from_block(block: str) -> list[str]:
    """Paths, Python modules and npm scripts named in a shell block that do not exist."""
    problems = []
    folder = ROOT
    for raw in block.splitlines():
        words = [word.strip("()") for word in raw.split("#", 1)[0].split()]
        if words[:1] == ["cd"] and not raw.startswith("("):  # "(cd x && ...)" ends with its line group
            folder = (folder / words[1]).resolve()
            if not folder.is_dir():
                problems.append(f"cd {words[1]}")
            continue
        for before, word in zip(["", *words], words, strict=False):
            if ".venv" in word or word.startswith("$env:"):
                continue  # made by the block itself; Windows path list
            if before == "-m" and word.startswith("app."):
                if not (ROOT / "backend" / (word.replace(".", "/") + ".py")).is_file():
                    problems.append(f"-m {word}")
            elif "=" in word and word.split("=", 1)[0].isupper():
                name, value = word.split("=", 1)
                if name == "PYTHONPATH":
                    problems += [part for part in value.split(":") if not (folder / part).is_dir()]
            elif "://" not in word and re.search(r"/|\.(?:py|txt|ya?ml|json|ts)$", word):
                if not (folder / word).exists():
                    problems.append(word)
        if words[:2] == ["npm", "run"]:
            package = folder / words[words.index("--prefix") + 1] if "--prefix" in words else folder
            scripts = json.loads((package / "package.json").read_text(encoding="utf-8"))["scripts"]
            if words[2] not in scripts:
                problems.append(f"npm run {words[2]}")
    return problems


def dast_without_zap(text: str) -> list[str]:
    return [line for line in text.splitlines() if re.search(r"\bdast\b", line, re.I) and "ZAP" not in line]


def test_numbers_equal_the_record_of_the_named_ci_run():
    run = re.search(r"\[CI run (\d+)\]\((https://github\.com/[^)/]+/[^)/]+/actions/runs/(\d+))\)", RECORD_SECTION)
    assert run and run.group(1) == run.group(3)
    sha = re.search(r"^\| Commit \| (\w{7}) \|", RECORD_SECTION, re.M).group(1)
    assert f"`{sha}`" in RECORD_SECTION
    pytest_n, playwright_n, vitest_n = (counted(f"{name} passed") for name in ("Pytest", "Playwright", "Vitest"))
    headline = (
        f"**{pytest_n:,} Pytest, {playwright_n:,} Playwright and {vitest_n:,} Vitest tests passed, "
        f"with {counted('Failed')} failed and {counted('Skipped')} skipped,** on commit `{sha}`"
    )
    assert headline in README
    assert f"[CI run {run.group(1)}]({run.group(2)})" in README


def test_record_run_is_not_older_than_the_date_in_the_readme():
    """The README date is the one the record gives, so the two cannot drift."""
    created = re.search(r"created (\d{4})-(\d{2})-(\d{2})T", RECORD_SECTION)
    assert created
    year, month, day = (int(part) for part in created.groups())
    months = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()
    assert f"{day} {months[month - 1]} {year}" in README


@pytest.mark.parametrize("name", ["README.md", "AGENTS.md"])
def test_everything_named_in_shell_blocks_exists(name):
    blocks = shell_blocks((ROOT / name).read_text(encoding="utf-8"))
    assert blocks
    assert [problem for block in blocks for problem in missing_from_block(block)] == []


@pytest.mark.parametrize("name", ["README.md", "AGENTS.md"])
def test_start_lines_are_the_ones_ci_runs(name):
    blocks = shell_blocks((ROOT / name).read_text(encoding="utf-8"))
    assert BACKEND_START in blocks
    assert FRONTEND_START in blocks
    assert any(block.endswith(COMPOSE_START) for block in blocks)

    workflow = [line.strip().split(" > ", 1)[0] for line in QUICKSTART.splitlines()]
    for block in (BACKEND_START, FRONTEND_START):
        lines = block.splitlines()
        assert any(workflow[i : i + len(lines)] == lines for i in range(len(workflow))), lines[0]
    assert f"run: {COMPOSE_START.strip()}" in workflow


def test_compose_block_sets_every_variable_the_file_requires():
    compose = (ROOT / "docker" / "compose.portfolio.yaml").read_text(encoding="utf-8")
    required = set(re.findall(r"\$\{(\w+):\?", compose))
    assert required
    for text in (README, AGENTS):
        block = next(b for b in shell_blocks(text) if b.endswith(COMPOSE_START))
        assert required == set(re.findall(r"^export (\w+)=", block, re.M))


def test_dast_is_only_the_zap_scan():
    assert "DAST" in README
    assert dast_without_zap(README) == []


def test_unsupported_claims_stay_out():
    text = README.lower()
    assert [claim for claim in UNSUPPORTED if claim in text] == []


def test_only_live_badges_and_the_licence():
    badges = re.findall(r"^\[!\[[^\]]*\]\(([^)]+)\)", README, re.M)
    assert badges
    for url in badges:
        assert "/actions/workflows/" in url or "/badge/License-" in url, url


# The checker itself: it must catch what it is meant to catch.


def test_checker_reports_what_does_not_exist():
    block = (
        "pytest tests/domains/airline/ -v\n"
        "python qa-engine/no_such_tool.py\n"
        "cd backend\n"
        "export PYTHONPATH=.:../no-such-engine\n"
        "python -m app.db.no_such_seed\n"
        "cd ../frontend\n"
        "npm run no-such-script\n"
    )
    assert missing_from_block(block) == [
        "tests/domains/airline/",
        "qa-engine/no_such_tool.py",
        "../no-such-engine",
        "-m app.db.no_such_seed",
        "npm run no-such-script",
    ]
    assert missing_from_block(BACKEND_START) == []
    assert dast_without_zap("DAST agent\nZAP scan (DAST)\n") == ["DAST agent"]
