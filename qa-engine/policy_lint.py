"""Fail-closed structural checks for the QA governance documents.

The engineering and test policies live as sections of docs/GOVERNANCE.md
(P3-9). This lint checks that the top-level governance files exist and that
docs/GOVERNANCE.md still has one non-empty section per policy.

Run: python qa-engine/policy_lint.py   (exit 0 = pass, 1 = fail)
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

GOVERNANCE_DOC = "docs/GOVERNANCE.md"

# Whole files that must exist on their own.
REQUIRED_FILES = [
    "SYSTEM_CONTEXT.md",
    "AGENTS.md",
    "COVERAGE_MATRIX.md",
    GOVERNANCE_DOC,
]

# H2 sections docs/GOVERNANCE.md must keep (one per former top-level policy file).
REQUIRED_SECTIONS = [
    "Documentation governance",
    "Test strategy",
    "Requirements and traceability",
    "Test data policy",
    "Locator strategy",
    "Coding standards",
    "API testing standards",
    "Controlled self-healing policy",
    "Failure analysis and root cause",
    "Test execution policy",
    "Reporting and evidence",
    "Security guardrails",
    "Definition of done",
    "Governance implementation matrix",
]

MIN_BYTES = 250
_FENCE = re.compile(r"^\s*(```|~~~)")


def h2_sections(text: str) -> dict[str, str]:
    """Map each H2 heading to its body (up to the next H2), ignoring code fences."""
    sections: dict[str, list[str]] = {}
    current: str | None = None
    in_fence = False
    for line in text.splitlines():
        if _FENCE.match(line):
            in_fence = not in_fence
        if not in_fence and line.startswith("## "):
            current = line[3:].strip()
            sections.setdefault(current, [])
            continue
        if current is not None:
            sections[current].append(line)
    return {name: "\n".join(body) for name, body in sections.items()}


def check(root: Path = ROOT) -> list[str]:
    errors: list[str] = []
    for name in REQUIRED_FILES:
        path = root / name
        if not path.is_file():
            errors.append(f"missing required policy: {name}")
            continue
        content = path.read_text(encoding="utf-8")
        if len(content.encode("utf-8")) < MIN_BYTES:
            errors.append(f"policy is unexpectedly short: {name}")
        if not content.lstrip().startswith("# "):
            errors.append(f"policy must begin with a Markdown H1: {name}")
        if "TODO" in content or "TBD" in content:
            errors.append(f"unresolved TODO/TBD marker in policy: {name}")

    governance = root / GOVERNANCE_DOC
    if governance.is_file():
        sections = h2_sections(governance.read_text(encoding="utf-8"))
        for title in REQUIRED_SECTIONS:
            body = sections.get(title)
            if body is None:
                errors.append(f"missing required section in {GOVERNANCE_DOC}: {title}")
            elif len(body.strip().encode("utf-8")) < MIN_BYTES:
                errors.append(f"section is unexpectedly short in {GOVERNANCE_DOC}: {title}")
    return errors


def main(root: Path = ROOT) -> int:
    errors = check(root)
    if errors:
        print("Governance policy validation FAILED:")
        for error in errors:
            print(f"- {error}")
        return 1
    print(
        f"Governance policy validation PASSED: {len(REQUIRED_FILES)} required files and "
        f"{len(REQUIRED_SECTIONS)} {GOVERNANCE_DOC} sections present and structurally valid."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
