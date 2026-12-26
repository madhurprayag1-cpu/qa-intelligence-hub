"""Documentation links resolve and the docs index lists every doc (P3-9).

Checks relative Markdown links in every top-level Markdown file and every file
under docs/ (README.md, AGENTS.md and docs/README.md included): the target file
must exist and, for a link to a Markdown
heading (``file.md#anchor``), the heading must exist. External links
(http, https, mailto) are not fetched. It also checks that docs/README.md
lists every Markdown file under docs/, that AGENTS.md stays a short guide, and
that the engineering-principle section numbers cited across the code base
("AGENTS.md Section N") still exist in docs/ENGINEERING_PRINCIPLES.md.

Line anchors (``file#L10-L20``) must point at lines that exist, and every test
that a security document names as evidence must still exist.
"""

from __future__ import annotations

import ast
import re
import unicodedata
from functools import lru_cache
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
ENTRY_DOCS = ["README.md", "AGENTS.md", "docs/README.md"]
ALL_DOCS = sorted(
    {str(p.relative_to(ROOT)) for p in ROOT.glob("*.md")}
    | {str(p.relative_to(ROOT)) for p in (ROOT / "docs").rglob("*.md")}
)
DOCS_INDEX = ROOT / "docs" / "README.md"
PRINCIPLES = ROOT / "docs" / "ENGINEERING_PRINCIPLES.md"
AGENTS_MAX_LINES = 300
# Documents that name tests as evidence for a control.
SECURITY_DOCS = [
    "docs/ASVS_MAPPING.md",
    "docs/SECURITY_ENDPOINT_INVENTORY.md",
    "docs/THREAT_MODEL.md",
    "docs/security/OWASP_LLM_TOP10.md",
]

_FENCE = re.compile(r"^\s*(```|~~~)")
_INLINE_CODE = re.compile(r"`[^`]*`")
_LINK = re.compile(r"!?\[[^\]]*\]\(\s*<?([^)\s>]+)>?(?:\s+\"[^\"]*\")?\s*\)")
_EXTERNAL = ("http://", "https://", "mailto:")
_LINE_ANCHOR = re.compile(r"L(\d+)(?:-L(\d+))?")
# A test file, a test function, or both: `test_file.py`, `tests/x/test_file.py`,
# `tests/x/test_file.py::test_name`, `test_name`, `test_prefix_*`. The lookbehind
# leaves out route parameters such as `{test_id}`.
_CITED_TEST = re.compile(
    r"(?P<file>(?<![\w{])[\w./-]*\btest_\w+\.py)(?:::(?P<member>test_\w+))?|(?<![\w{/.])(?P<name>test_\w+\*?)"
)


def _prose_lines(text: str) -> list[str]:
    """Lines outside fenced code blocks, with inline code removed."""
    lines, in_fence = [], False
    for line in text.splitlines():
        if _FENCE.match(line):
            in_fence = not in_fence
            continue
        if not in_fence:
            lines.append(_INLINE_CODE.sub("", line))
    return lines


def relative_links(text: str) -> list[str]:
    links = []
    for line in _prose_lines(text):
        for target in _LINK.findall(line):
            if not target.startswith(_EXTERNAL):
                links.append(target)
    return links


def heading_slug(heading: str) -> str:
    """GitHub's anchor for a heading: lower case, punctuation dropped, spaces to hyphens."""
    text = heading.strip().lower()
    kept = []
    for ch in text:
        if ch in (" ", "-", "_") or unicodedata.category(ch)[0] in ("L", "N"):
            kept.append(ch)
    return "".join(kept).replace(" ", "-")


def anchors(text: str) -> set[str]:
    seen: dict[str, int] = {}
    result = set()
    for line in _prose_lines(text):
        match = re.match(r"^#{1,6}\s+(.*?)\s*#*\s*$", line)
        if not match:
            continue
        slug = heading_slug(match.group(1))
        count = seen.get(slug, 0)
        seen[slug] = count + 1
        result.add(slug if count == 0 else f"{slug}-{count}")
    return result


def broken_links(doc: Path) -> list[str]:
    text = doc.read_text(encoding="utf-8")
    problems = []
    for target in relative_links(text):
        path_part, _, fragment = target.partition("#")
        dest = doc if not path_part else (doc.parent / path_part).resolve()
        if not dest.exists():
            problems.append(f"{target}: no such file")
            continue
        if fragment and dest.suffix == ".md" and not fragment.startswith("L"):
            if fragment not in anchors(dest.read_text(encoding="utf-8")):
                problems.append(f"{target}: no heading '#{fragment}'")
    return problems


def broken_line_anchors(doc: Path) -> list[str]:
    """Links to ``file#L10`` or ``file#L10-L20`` whose lines do not exist."""
    problems = []
    for target in relative_links(doc.read_text(encoding="utf-8")):
        path_part, _, fragment = target.partition("#")
        match = _LINE_ANCHOR.fullmatch(fragment)
        dest = doc if not path_part else (doc.parent / path_part).resolve()
        if not match or not dest.is_file():
            continue
        first, last = int(match[1]), int(match[2] or match[1])
        count = len(dest.read_text(encoding="utf-8").splitlines())
        if not 1 <= first <= last <= count:
            problems.append(f"{target}: the file has {count} lines")
    return problems


def _test_functions(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    return {
        node.name
        for node in ast.walk(tree)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test_")
    }


@lru_cache(maxsize=1)
def python_tests() -> dict[str, set[str]]:
    """Test file (repository path) -> the names of its test functions."""
    files = [p for folder in ("tests", "backend/tests") for p in (ROOT / folder).rglob("test_*.py")]
    return {p.relative_to(ROOT).as_posix(): _test_functions(p) for p in files}


def missing_cited_tests(text: str, tests: dict[str, set[str]]) -> list[str]:
    """Tests named in inline code in ``text`` that are not in ``tests``."""
    every_name = set().union(*tests.values())
    missing = []
    for span in _INLINE_CODE.findall(text):
        for cited in _CITED_TEST.finditer(span):
            file, member, name = cited["file"], cited["member"], cited["name"]
            if file:
                names = [tests[path] for path in tests if path == file or path.endswith(f"/{file}")]
                found = any(member is None or member in group for group in names)
            elif name.endswith("*"):
                found = any(test.startswith(name[:-1]) for test in every_name)
            else:
                found = name in every_name
            if not found:
                missing.append(cited[0])
    return missing


def test_entry_docs_exist():
    assert set(ENTRY_DOCS) <= set(ALL_DOCS)


@pytest.mark.parametrize("name", ALL_DOCS)
def test_relative_links_resolve(name):
    doc = ROOT / name
    assert doc.is_file(), name
    assert broken_links(doc) == []


@pytest.mark.parametrize("name", ALL_DOCS)
def test_line_anchors_resolve(name):
    assert broken_line_anchors(ROOT / name) == []


def test_line_anchors_are_checked_in_every_doc():
    """No document is left out of the check above."""
    [mark] = test_line_anchors_resolve.pytestmark
    assert mark.args == ("name", ALL_DOCS)


@pytest.mark.parametrize("name", SECURITY_DOCS)
def test_tests_cited_in_security_docs_exist(name):
    assert missing_cited_tests((ROOT / name).read_text(encoding="utf-8"), python_tests()) == []


def test_docs_index_lists_every_doc():
    listed = {
        (DOCS_INDEX.parent / target.partition("#")[0]).resolve()
        for target in relative_links(DOCS_INDEX.read_text(encoding="utf-8"))
    }
    docs = {p.resolve() for p in (ROOT / "docs").rglob("*.md") if p.resolve() != DOCS_INDEX.resolve()}
    missing = sorted(str(p.relative_to(ROOT)) for p in docs - listed)
    assert missing == [], f"add these to docs/README.md: {missing}"


def test_agents_md_is_a_short_guide():
    text = (ROOT / "AGENTS.md").read_text(encoding="utf-8")
    assert len(text.splitlines()) < AGENTS_MAX_LINES
    # CLAUDE.md and docs/INCIDENT_RUNBOOK.md cite AGENTS.md section 41.
    assert "## Unattended sessions (section 41)" in text
    assert "docs/ENGINEERING_PRINCIPLES.md" in text


def test_engineering_principles_keep_section_numbers():
    """Code comments cite "AGENTS.md Section N" (1-40); those sections live here now."""
    text = PRINCIPLES.read_text(encoding="utf-8")
    numbers = [int(n) for n in re.findall(r"^## (\d+)\. ", text, flags=re.MULTILINE)]
    assert numbers == list(range(1, 41))


# The checker itself: it must catch what it is meant to catch.


def test_checker_reports_missing_file_and_heading(tmp_path):
    (tmp_path / "other.md").write_text("# Title\n\n## Real heading\n", encoding="utf-8")
    doc = tmp_path / "doc.md"
    doc.write_text(
        "[ok](other.md) [ok](other.md#real-heading) [web](https://example.com)\n"
        "[gone](missing.md) [bad](other.md#no-such-heading)\n"
        "`[code](ignored.md)`\n```\n[fenced](ignored.md)\n```\n",
        encoding="utf-8",
    )
    assert broken_links(doc) == [
        "missing.md: no such file",
        "other.md#no-such-heading: no heading '#no-such-heading'",
    ]


def test_heading_slug_matches_github():
    assert heading_slug("Start here") == "start-here"
    assert heading_slug("7. Promoting to production (8 PM)") == "7-promoting-to-production-8-pm"
    assert heading_slug("🚀 Quickstart") == "-quickstart"


def test_checker_reports_line_anchor_past_the_end(tmp_path):
    (tmp_path / "code.py").write_text("one\ntwo\nthree\n", encoding="utf-8")
    doc = tmp_path / "doc.md"
    doc.write_text(
        "[ok](code.py#L1) [ok](code.py#L2-L3) [end](code.py#L3-L4) [zero](code.py#L0) [order](code.py#L3-L2)\n",
        encoding="utf-8",
    )
    assert broken_line_anchors(doc) == [
        "code.py#L3-L4: the file has 3 lines",
        "code.py#L0: the file has 3 lines",
        "code.py#L3-L2: the file has 3 lines",
    ]


def test_checker_reports_cited_tests_that_do_not_exist():
    tests = {"tests/api/test_a.py": {"test_one", "test_two_ways"}, "tests/unit/test_b.py": {"test_three"}}
    text = (
        "`test_one`, `test_two_*`, `tests/api/test_a.py`, `test_b.py`, `tests/api/test_a.py::test_one`, "
        "`/qa/tests/{test_id}`, test_not_code\n"
        "`test_gone`, `test_gone_*`, `tests/api/test_gone.py`, `tests/api/test_a.py::test_three`\n"
    )
    assert missing_cited_tests(text, tests) == [
        "test_gone",
        "test_gone_*",
        "tests/api/test_gone.py",
        "tests/api/test_a.py::test_three",
    ]
