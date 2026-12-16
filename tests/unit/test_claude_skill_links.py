"""Every repository skill in .agents/skills must be loadable by Claude Code.

Claude Code discovers project skills under .claude/skills/<name>/SKILL.md and
some builds skip symlinked directories, so .claude/skills holds real copies.
.agents/skills (vendor-neutral, AGENTS.md section 7) is canonical: edit there,
then copy to .claude/skills. This test fails when a copy is missing or stale.
"""

from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / ".agents" / "skills"
COPIES = ROOT / ".claude" / "skills"
SKILLS = sorted(p.name for p in SOURCE.iterdir() if (p / "SKILL.md").is_file())


def test_repository_has_skills():
    assert SKILLS, "expected at least one skill under .agents/skills"


@pytest.mark.parametrize("name", SKILLS)
def test_skill_copy_matches_canonical(name):
    copy = COPIES / name / "SKILL.md"
    assert copy.is_file() and not copy.parent.is_symlink(), f".claude/skills/{name}/SKILL.md must be a real file"
    canonical = (SOURCE / name / "SKILL.md").read_bytes()
    assert copy.read_bytes() == canonical, (
        f".claude/skills/{name}/SKILL.md is stale; copy it from .agents/skills/{name}/SKILL.md"
    )
    text = canonical.decode("utf-8")
    assert text.startswith("---\n") and f"\nname: {name}\n" in text and "\ndescription: " in text


def test_no_extra_copies():
    assert sorted(p.name for p in COPIES.iterdir()) == SKILLS
