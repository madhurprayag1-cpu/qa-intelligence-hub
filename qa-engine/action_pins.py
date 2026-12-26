"""Check that GitHub Actions are pinned to a commit SHA and checkouts drop the token.

A tag such as ``actions/checkout@v7`` can be moved by whoever controls the
action's repository, so a compromised tag runs new code in our CI (the 2025
tj-actions/changed-files incident). A 40-character commit SHA cannot move.
Each pin must carry a ``# vX.Y.Z`` comment so humans and Dependabot can see
which release it is.

Allowed without a SHA: local actions (``./path``) and ``docker://`` images
pinned by ``@sha256:`` digest.

``actions/checkout`` leaves the job's token readable to every later step unless
``persist-credentials: false`` is set. Each checkout must say so, block style
under ``with:``. A job that pushes sets ``true`` with a comment that says why.

Usage::

    python qa-engine/action_pins.py .github/workflows

Exit codes: 0 no problem, 1 problems found, 2 bad input.
"""

from __future__ import annotations

import argparse
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, List, Sequence

# Block-style step keys, bare or quoted (``uses:``, ``"uses":``, ``'uses':``).
USES_RE = re.compile(r"^\s*(?:-\s+)?(?P<q>[\"']?)uses(?P=q):\s*(?P<ref>[^\s#]+)\s*(?P<comment>#.*)?$")
SHA_RE = re.compile(r"^[0-9a-f]{40}$")
VERSION_COMMENT_RE = re.compile(r"^#\s*v\d+(\.\d+)*\b")
DOCKER_DIGEST_RE = re.compile(r"^docker://[^@\s]+@sha256:[0-9a-f]{64}$")
CHECKOUT_RE = re.compile(r"^actions/checkout(?:@|$)", re.I)
PERSIST_RE = re.compile(r"^\s*persist-credentials:\s*(?P<value>\$\{\{.*?\}\}|[^\s#]+)\s*(?P<comment>#.*)?$")


@dataclass(frozen=True)
class PinViolation:
    path: str
    line: int
    ref: str
    reason: str

    def __str__(self) -> str:
        return f"{self.path}:{self.line}: {self.ref}: {self.reason}"


def check_line(path: str, line_no: int, line: str) -> List[PinViolation]:
    match = USES_RE.match(line)
    if not match:
        return []
    ref = match.group("ref").strip("'\"")
    comment = (match.group("comment") or "").strip()
    if ref.startswith("./"):
        return []
    if ref.startswith("docker://"):
        if DOCKER_DIGEST_RE.match(ref):
            return []
        return [PinViolation(path, line_no, ref, "docker image must be pinned by @sha256 digest")]
    if "@" not in ref:
        return [PinViolation(path, line_no, ref, "missing @<commit-sha>")]
    _, version = ref.rsplit("@", 1)
    if not SHA_RE.match(version):
        return [PinViolation(path, line_no, ref, "must be pinned to a full 40-character commit SHA")]
    if not VERSION_COMMENT_RE.match(comment):
        return [PinViolation(path, line_no, ref, "missing '# vX.Y.Z' version comment")]
    return []


def _indent(line: str) -> int:
    return len(line) - len(line.lstrip(" "))


def _is_content(line: str) -> bool:
    return bool(line.strip()) and not line.lstrip().startswith("#")


def _step_lines(lines: Sequence[str], index: int) -> List[str]:
    """The step that holds ``lines[index]``, with its ``- `` marker blanked out."""
    key_indent = len(lines[index]) - len(lines[index].lstrip(" -"))
    start = index
    while start > 0 and not (lines[start].lstrip().startswith("- ") and _indent(lines[start]) < key_indent):
        start -= 1
    end = index + 1
    while end < len(lines) and not (_is_content(lines[end]) and _indent(lines[end]) < key_indent):
        end += 1
    return [lines[start].replace("- ", "  ", 1), *lines[start + 1 : end]]


def _with_inputs(step: Sequence[str]) -> List[str]:
    """The direct keys of the step's ``with:`` block (no text nested deeper)."""
    content = [line for line in step if _is_content(line)]
    key_indent = _indent(content[0])
    inputs: List[str] = []
    inside = False
    for line in content:
        if _indent(line) == key_indent:
            inside = re.match(r"^\s*with:\s*(#.*)?$", line) is not None
        elif inside:
            inputs.append(line)
    return [line for line in inputs if _indent(line) == _indent(inputs[0])]


def check_checkouts(path: str, lines: Sequence[str]) -> List[PinViolation]:
    violations: List[PinViolation] = []
    for index, line in enumerate(lines):
        uses = USES_RE.match(line)
        ref = uses.group("ref").strip("'\"") if uses else ""
        if not CHECKOUT_RE.match(ref):
            continue
        found = [m for m in map(PERSIST_RE.match, _with_inputs(_step_lines(lines, index))) if m]
        reason = None
        if not found:
            reason = "must set persist-credentials under with: (false, or true with a reason comment)"
        else:
            value = found[0].group("value").strip("'\"").lower()
            if value not in {"true", "false"}:
                reason = "persist-credentials must be true or false"
            elif value == "true" and not (found[0].group("comment") or "").strip("# "):
                reason = "persist-credentials: true needs a reason comment on the same line"
        if reason:
            violations.append(PinViolation(path, index + 1, ref, reason))
    return violations


def check_files(paths: Iterable[Path]) -> List[PinViolation]:
    violations: List[PinViolation] = []
    for path in paths:
        lines = path.read_text(encoding="utf-8").splitlines()
        for line_no, line in enumerate(lines, start=1):
            violations.extend(check_line(str(path), line_no, line))
        violations.extend(check_checkouts(str(path), lines))
    return violations


def workflow_files(targets: Iterable[str]) -> List[Path]:
    files: List[Path] = []
    for target in targets:
        path = Path(target)
        if path.is_dir():
            files.extend(sorted(p for p in path.rglob("*") if p.suffix in {".yml", ".yaml"}))
        elif path.is_file():
            files.append(path)
        else:
            raise FileNotFoundError(target)
    return files


def main(argv: List[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("targets", nargs="+", help="workflow files or directories")
    args = parser.parse_args(argv)
    try:
        files = workflow_files(args.targets)
    except FileNotFoundError as exc:
        print(f"error: path not found: {exc}", file=sys.stderr)
        return 2
    violations = check_files(files)
    for violation in violations:
        print(violation)
    print(f"Checked {len(files)} file(s): {len(violations)} problem(s).")
    return 1 if violations else 0


if __name__ == "__main__":
    sys.exit(main())
