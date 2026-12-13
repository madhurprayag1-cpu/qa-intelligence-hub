"""Check that every GitHub Action reference is pinned to a full commit SHA.

A tag such as ``actions/checkout@v7`` can be moved by whoever controls the
action's repository, so a compromised tag runs new code in our CI (the 2025
tj-actions/changed-files incident). A 40-character commit SHA cannot move.
Each pin must carry a ``# vX.Y.Z`` comment so humans and Dependabot can see
which release it is.

Allowed without a SHA: local actions (``./path``) and ``docker://`` images
pinned by ``@sha256:`` digest.

Usage::

    python qa-engine/action_pins.py .github/workflows

Exit codes: 0 all pinned, 1 unpinned references found, 2 bad input.
"""
from __future__ import annotations

import argparse
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, List

# Block-style step keys, bare or quoted (``uses:``, ``"uses":``, ``'uses':``).
USES_RE = re.compile(
    r"^\s*(?:-\s+)?(?P<q>[\"']?)uses(?P=q):\s*(?P<ref>[^\s#]+)\s*(?P<comment>#.*)?$"
)
SHA_RE = re.compile(r"^[0-9a-f]{40}$")
VERSION_COMMENT_RE = re.compile(r"^#\s*v\d+(\.\d+)*\b")
DOCKER_DIGEST_RE = re.compile(r"^docker://[^@\s]+@sha256:[0-9a-f]{64}$")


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


def check_files(paths: Iterable[Path]) -> List[PinViolation]:
    violations: List[PinViolation] = []
    for path in paths:
        for line_no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            violations.extend(check_line(str(path), line_no, line))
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
    print(f"Checked {len(files)} file(s): {len(violations)} unpinned action reference(s).")
    return 1 if violations else 0


if __name__ == "__main__":
    sys.exit(main())
