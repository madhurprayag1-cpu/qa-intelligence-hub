"""Check that an agent's branch only changes the paths that agent owns.

The ownership map is .agents/ownership.json (docs/MULTI_AGENT_RULES.md). The
first rule whose path matches a file decides its owner. A worker may change
files it owns and files marked 'shared' or 'generated'. The orchestrator may
change only its own board files. The integrator may change anything except
'human' files. The verifier changes nothing. No agent changes 'human' files.

Renames count as a delete plus an add, so moving a file needs ownership of
both paths.

Branches not named agent/<agent>/<task-id> are not checked (exit 0).

Usage:
  python qa-engine/agent_ownership.py --branch agent/backend-agent/T12 --base origin/main
  python qa-engine/agent_ownership.py --branch "$HEAD_REF" --base HEAD^1 --exact-base --map-ref HEAD^1   (CI)
  python qa-engine/agent_ownership.py --agent frontend-agent --files a.ts b.ts
  python qa-engine/agent_ownership.py --owner backend/app/main.py
  python qa-engine/agent_ownership.py --validate
Exit 0 = pass, 1 = violation or bad map, 2 = usage error.

Standard library only: CI runs it before installing dependencies.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(os.environ.get("QA_OWNERSHIP_REPO_ROOT", Path(__file__).resolve().parents[1])).resolve()
MAP_PATH = ROOT / ".agents" / "ownership.json"
SPECIAL_OWNERS = {"shared", "generated", "integrator", "human"}
BRANCH_RE = re.compile(r"^agent/([a-z0-9-]+)/[A-Za-z0-9._-]+$")


def load_map(path: Path = MAP_PATH, ref: str | None = None) -> dict:
    """Load the map from the working tree, or from a git ref (CI uses the base, so a PR cannot edit its own rules)."""
    if ref is None:
        return json.loads(path.read_text(encoding="utf-8"))
    result = subprocess.run(
        ["git", "show", f"{ref}:{path.relative_to(ROOT).as_posix()}"],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
    )
    return json.loads(result.stdout)


def _pattern_to_regex(pattern: str) -> re.Pattern[str]:
    """'**' matches any characters (slashes too); '*' and '?' stay inside one path part."""
    out = []
    i = 0
    while i < len(pattern):
        if pattern.startswith("**", i):
            out.append(".*")
            i += 2
        elif pattern[i] == "*":
            out.append("[^/]*")
            i += 1
        elif pattern[i] == "?":
            out.append("[^/]")
            i += 1
        else:
            out.append(re.escape(pattern[i]))
            i += 1
    return re.compile("^" + "".join(out) + "$")


def owner_of(path: str, ownership: dict) -> str | None:
    for rule in ownership["rules"]:
        if _pattern_to_regex(rule["path"]).match(path):
            return rule["owner"]
    return None


def validate(ownership: dict) -> list[str]:
    errors = []
    agents = set(ownership.get("agents", {}))
    for needed in ("orchestrator", "integrator", "verifier"):
        if needed not in agents:
            errors.append(f"missing required role: {needed}")
    owners_used = set()
    for index, rule in enumerate(ownership.get("rules", [])):
        owner = rule.get("owner")
        if not rule.get("path") or not owner:
            errors.append(f"rule {index} needs 'path' and 'owner'")
            continue
        if owner not in agents and owner not in SPECIAL_OWNERS:
            errors.append(f"rule {index} ({rule['path']}): unknown owner '{owner}'")
        if owner == "verifier":
            errors.append(f"rule {index} ({rule['path']}): the verifier must not own files")
        owners_used.add(owner)
    rules = ownership.get("rules", [])
    if not rules or rules[-1].get("path") != "**":
        errors.append("the last rule must be a '**' catch-all, so every file has an owner")
    workers = agents - {"orchestrator", "integrator", "verifier"}
    for agent in sorted(workers - owners_used):
        errors.append(f"agent '{agent}' owns no paths")
    return errors


def violations(agent: str, files: list[str], ownership: dict) -> list[str]:
    if agent not in ownership["agents"]:
        return [f"unknown agent '{agent}' (not in .agents/ownership.json)"]
    found = []
    for path in files:
        owner = owner_of(path, ownership)
        if owner == "human":
            found.append(f"{path}: owner-only file; no agent may change it")
        elif agent == "verifier":
            found.append(f"{path}: the verifier changes no files")
        elif agent == "integrator" or owner == agent:
            continue
        elif agent != "orchestrator" and owner in ("shared", "generated"):
            continue
        else:
            found.append(f"{path}: owned by '{owner}', not '{agent}'")
    return found


def agent_from_branch(branch: str) -> str | None:
    match = BRANCH_RE.match(branch)
    return match.group(1) if match else None


def changed_files(base: str, exact: bool = False) -> list[str]:
    """Files changed on this branch. By default diff from the merge base
    (base...HEAD), so commits merged to base later do not count. With exact,
    diff base..HEAD (CI: HEAD is the PR merge commit and base its first parent).
    --no-renames lists both sides of a move; -z keeps unusual paths unquoted."""
    span = f"{base}..HEAD" if exact else f"{base}...HEAD"
    result = subprocess.run(
        ["git", "diff", "--name-only", "--no-renames", "-z", span],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
    )
    return [name for name in result.stdout.split("\0") if name]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--branch", help="branch name; agent/<agent>/<task-id> is checked, others pass")
    parser.add_argument("--agent", help="agent name (instead of --branch)")
    parser.add_argument("--base", help="git ref to diff against, e.g. origin/main")
    parser.add_argument("--exact-base", action="store_true", help="diff base..HEAD instead of base...HEAD")
    parser.add_argument("--map-ref", help="read the ownership map from this git ref (CI: the base)")
    parser.add_argument("--files", nargs="*", help="changed files (instead of --base)")
    parser.add_argument("--owner", help="print the owner of one path and exit")
    parser.add_argument("--validate", action="store_true", help="only validate the map")
    args = parser.parse_args(argv)

    agent = args.agent
    if not (args.validate or args.owner) and agent is None:
        if not args.branch:
            parser.error("give --agent or --branch")
        agent = agent_from_branch(args.branch)
        if agent is None:
            if args.branch.startswith("agent/"):
                print(f"branch '{args.branch}' must be named agent/<agent>/<task-id>")
                return 1
            print(f"branch '{args.branch}' is not an agent branch; nothing to check")
            return 0

    try:
        ownership = load_map(ref=args.map_ref)
    except (subprocess.CalledProcessError, OSError, json.JSONDecodeError) as exc:
        print(f"ownership map: cannot load ({exc})")
        return 1
    errors = validate(ownership)
    if errors:
        for error in errors:
            print(f"ownership map: {error}")
        return 1
    if args.validate:
        print("ownership map: OK")
        return 0
    if args.owner:
        print(owner_of(args.owner, ownership))
        return 0

    if args.files is not None:
        files = args.files
    elif args.base:
        files = changed_files(args.base, exact=args.exact_base)
    else:
        parser.error("give --base or --files")
        return 2

    found = violations(agent, files, ownership)
    if found:
        print(f"Agent '{agent}' changed files it does not own (docs/MULTI_AGENT_RULES.md):")
        for line in found:
            print(f"  - {line}")
        print("Send a change request to the owning agent via the orchestrator instead.")
        return 1
    print(f"Agent '{agent}': {len(files)} changed file(s), all within ownership.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
