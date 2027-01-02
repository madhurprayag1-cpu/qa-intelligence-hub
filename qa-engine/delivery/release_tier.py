"""Fail-closed tier check for a production release.

Compares the serving revision with the release candidate, classifies the whole
change with delivery.analysis (highest tier wins, unknown goes up) and allows a
tier 2, 3 or unknown change only with an owner approval for that exact SHA.
It only adds a stop: a zero exit means "not blocked by tier", never "approved".

An approval is a commit comment on the candidate SHA whose body has a line
`APPROVE-RELEASE <40-hex sha>` naming that same SHA, written by the owner's
account and never edited. Limit (FACT, tested 2027-01-02): comments made by an
agent through `gh` are authored by the owner's own login, so this check cannot
tell a person from an agent acting as that person. It stops accidents, not a
determined insider.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

from delivery.analysis import classify

OWNER_ID = 319749839  # madhurprayag1-cpu, see docs/MULTI_AGENT_RULES.md
_SHA = re.compile(r"[0-9a-f]{40}")
_LINE = re.compile(r"(?m)^APPROVE-RELEASE ([0-9a-f]{40})[ \t]*$")
MAX_PATHS = 2000


def _git(repo: Path, *argv: str) -> bytes:
    done = subprocess.run(["git", "-C", str(repo), *argv], capture_output=True, timeout=60, check=False)
    if done.returncode or len(done.stdout) > 5_000_000:
        raise ValueError(f"git {argv[0]} failed or too large")
    return done.stdout


def change_between(repo: Path, previous: str, candidate: str) -> tuple[tuple[str, ...], int]:
    """Changed paths and changed lines from the serving revision to the candidate."""
    if not _SHA.fullmatch(previous) or not _SHA.fullmatch(candidate) or previous == candidate:
        raise ValueError("need two different full SHAs")
    _git(repo, "merge-base", "--is-ancestor", previous, candidate)
    names = _git(repo, "diff", "--no-ext-diff", "--no-renames", "--name-only", "-z", previous, candidate, "--")
    paths = tuple(p.decode("utf-8") for p in names.split(b"\0") if p)
    if not paths or len(paths) > MAX_PATHS:
        raise ValueError("empty or oversized change")
    lines = 0
    numstat = _git(repo, "diff", "--no-ext-diff", "--no-renames", "--numstat", previous, candidate, "--")
    for row in numstat.decode("utf-8").splitlines():
        added, removed, _ = row.split("\t", 2)
        lines += (int(added) + int(removed)) if added.isdigit() and removed.isdigit() else 10**6
    return paths, lines


def has_owner_approval(comments: object, sha: str) -> bool:
    """True when an unedited owner comment approves exactly this SHA."""
    if not isinstance(comments, list):
        return False
    for c in comments:
        try:
            body, user = c["body"], c["user"]
            if (
                user["id"] == OWNER_ID
                and type(user["id"]) is int
                and c["created_at"] == c["updated_at"]
                and isinstance(body, str)
                and sha in _LINE.findall(body)
            ):
                return True
        except (KeyError, TypeError):
            continue
    return False


def decide(paths: tuple[str, ...], lines: int, comments: object, sha: str) -> tuple[bool, int, tuple[str, ...]]:
    """(allowed, tier, reasons). Tier 2 and above need an approval for this exact SHA."""
    tier = classify(paths, "", diff_lines=lines)
    if tier.tier <= 1:
        return True, tier.tier, tier.reasons
    if tier.tier == 2 and has_owner_approval(comments, sha):
        return True, tier.tier, (*tier.reasons, "owner approval found for this SHA")
    return False, tier.tier, tier.reasons


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--repo", default=".")
    p.add_argument("--previous", required=True, help="serving revision SHA")
    p.add_argument("--candidate", required=True, help="release candidate SHA")
    p.add_argument("--comments-json", help="commit comments of the candidate, from the GitHub API")
    args = p.parse_args(argv)
    try:
        if _SHA.fullmatch(args.previous) and args.previous == args.candidate:
            # Re-releasing the revision that is already serving changes nothing.
            print("tier=0 changed_paths=0 changed_lines=0\n  candidate equals the serving revision")
            return 0
        paths, lines = change_between(Path(args.repo), args.previous, args.candidate)
        comments = json.loads(Path(args.comments_json).read_text(encoding="utf-8")) if args.comments_json else []
        allowed, tier, reasons = decide(paths, lines, comments, args.candidate)
    except (ValueError, OSError, json.JSONDecodeError, KeyError, UnicodeDecodeError) as exc:
        print(f"::error title=Release blocked::tier check could not run: {exc}")
        return 1
    print(f"tier={tier} changed_paths={len(paths)} changed_lines={lines}")
    for r in reasons:
        print(f"  {r}")
    if not allowed:
        print(
            f"::error title=Release blocked::Tier {tier} change needs an owner approval for exactly "
            f"{args.candidate}: a commit comment line 'APPROVE-RELEASE {args.candidate}'."
        )
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
