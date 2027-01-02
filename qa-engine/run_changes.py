"""Record which commits and files lie between two retained CI runs.

Reads only real git history for the revisions of runs that are already
retained under .qa/evidence and .qa/test-history. It writes
.qa/run-changes.json, which the test-history API uses to explain a
fail-to-pass change. Nothing is guessed: a pair whose revisions are not in the
local clone is left out and the API then says "not recorded".

    python qa-engine/run_changes.py          # write .qa/run-changes.json
    python qa-engine/run_changes.py --check  # exit 1 when the file is stale
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / ".qa" / "run-changes.json"
RUN_FILE = re.compile(r"RUN-CI-([1-9][0-9]{0,19})-([A-F0-9]{8})(?:-A[1-9][0-9]*)?\.json\.gz\.b64")
SHA = re.compile(r"[0-9a-f]{40}")
PR = re.compile(r"\(#([0-9]{1,7})\)\s*$")
MAX_COMMITS = 50
MAX_FILES = 2000
CONTROL = re.compile(r"[\x00-\x1f\x7f]")


def _git(*args: str) -> str | None:
    result = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, check=False)
    return result.stdout if result.returncode == 0 else None


def retained_revisions() -> list[tuple[int, str]]:
    """(workflow run number, full revision) for every retained run whose revision resolves locally."""
    found: dict[int, str] = {}
    for directory in (ROOT / ".qa" / "evidence", ROOT / ".qa" / "test-history"):
        if not directory.is_dir():
            continue
        for path in directory.iterdir():
            match = RUN_FILE.fullmatch(path.name)
            if not match:
                continue
            full = (_git("rev-parse", "--verify", "--quiet", f"{match.group(2).lower()}^{{commit}}") or "").strip()
            if SHA.fullmatch(full):
                found[int(match.group(1))] = full
    return sorted(found.items())


def build() -> dict:
    revisions = retained_revisions()
    pairs: dict[str, dict] = {}
    for (_, older), (_, newer) in zip(revisions, revisions[1:]):
        if older == newer:
            continue
        log = _git("log", "--format=%H%x09%s", f"{older}..{newer}")
        files = _git("diff", "--name-only", older, newer)
        if log is None or files is None:
            continue
        commits = []
        lines = [line for line in log.splitlines() if line]
        for line in lines[:MAX_COMMITS]:
            sha, _, subject = line.partition("\t")
            subject = CONTROL.sub(" ", subject)[:120]
            pr = PR.search(subject)
            commits.append({"sha": sha, "subject": subject, "pr": int(pr.group(1)) if pr else None})
        names = sorted(name for name in files.splitlines() if name and not CONTROL.search(name))
        pairs[f"{older}..{newer}"] = {
            "commit_count": len(lines),
            "commits": commits,
            "changed_files": names[:MAX_FILES],
            "files_truncated": len(names) > MAX_FILES,
        }
    return {"schema": 1, "pairs": pairs}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    text = json.dumps(build(), indent=1, sort_keys=True) + "\n"
    if args.check:
        current = OUT.read_text(encoding="utf-8") if OUT.is_file() else ""
        if current != text:
            print("run-changes.json is stale: run python qa-engine/run_changes.py", file=sys.stderr)
            return 1
        return 0
    OUT.write_text(text, encoding="utf-8")
    print(f"wrote {OUT.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
