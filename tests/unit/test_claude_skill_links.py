"""Every repository skill in .agents/skills must be loadable by Claude Code.

Claude Code discovers project skills under .claude/skills/<name>/SKILL.md. The
skills are owned in .agents/skills (vendor-neutral, see AGENTS.md section 7);
.claude/skills holds relative symlinks to them so there is a single copy.
"""
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / ".agents" / "skills"
LINKS = ROOT / ".claude" / "skills"
SKILLS = sorted(p.name for p in SOURCE.iterdir() if (p / "SKILL.md").is_file())


def test_repository_has_skills():
    assert SKILLS, "expected at least one skill under .agents/skills"


@pytest.mark.parametrize("name", SKILLS)
def test_skill_is_linked_for_claude_code(name):
    link = LINKS / name
    if link.is_symlink():
        assert link.resolve() == (SOURCE / name).resolve()
    else:
        # core.symlinks=false checkouts (e.g. Windows) store the link as a text
        # file holding the relative target; accept that and read the real dir.
        assert link.is_file(), f".claude/skills/{name} must link to .agents/skills/{name}"
        target = link.read_text(encoding="utf-8").strip()
        assert (link.parent / target).resolve() == (SOURCE / name).resolve()
        link = SOURCE / name
    text = (link / "SKILL.md").read_text(encoding="utf-8")
    assert text.startswith("---\n") and f"\nname: {name}\n" in text and "\ndescription: " in text


def test_no_dangling_or_extra_links():
    assert sorted(p.name for p in LINKS.iterdir()) == SKILLS
