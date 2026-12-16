"""Delete branches whose work is already in the default branch.

A branch is deleted only when ALL of these hold:

- it is not the default branch and not protected;
- no open pull request uses it as its head branch;
- its name does not match a ``--keep`` pattern;
- its tip commit is at least ``--min-age-days`` old;
- merging it into the default branch would change nothing: the tree of
  ``git merge-tree --write-tree <default> <branch>`` equals the default
  branch's tree. This catches merge, rebase AND squash merges, unlike
  ``ahead_by == 0``. A branch with any change not in main (or a conflict) is
  kept.

Usage (see ``docs/BRANCH_CLEANUP.md``)::

    python qa-engine/branch_cleanup.py --min-age-days 3 [--dry-run]
    python qa-engine/branch_cleanup.py --branch feature/x --min-age-days 0

Environment: ``GITHUB_TOKEN`` (always required; deleting needs
contents:write), ``GITHUB_REPOSITORY`` (owner/name), ``GITHUB_API_URL``.
Git must run inside a clone of the repository with full history; with
``--no-fetch`` the remote-tracking refs must already be current.

Exit codes: 0 done, 1 GitHub API or git error, 2 bad input.
"""

from __future__ import annotations

import argparse
import fnmatch
import os
import re
import subprocess
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path
from urllib.parse import quote

from qa_alert import (
    DEFAULT_API_URL,
    REPOSITORY_PATTERN,
    GitHubApiError,
    GitHubClient,
    make_requester,
)

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_BAD_INPUT = 2
SECONDS_PER_DAY = 86_400
MAX_PAGES = 20  # 2000 branches / open PRs: a safety stop, not a real limit
BRANCH_PATTERN = re.compile(r"^[A-Za-z0-9._/-]{1,250}$")

KEEP = "keep"
DELETE = "delete"


class CleanupInputError(ValueError):
    """Arguments or environment that cannot be used."""


class GitError(RuntimeError):
    """A git command failed."""


@dataclass(frozen=True)
class BranchFacts:
    name: str
    protected: bool
    has_open_pr: bool
    age_days: float | None  # None: unknown (treated as too young)
    fully_merged: bool | None  # None: not checked (an earlier rule already keeps it)


def decide(facts: BranchFacts, default_branch: str, min_age_days: float, keep_patterns: list[str]) -> tuple[str, str]:
    """Pure decision: (KEEP|DELETE, reason). Every unsure case keeps the branch."""
    if facts.name == default_branch:
        return KEEP, "default branch"
    if facts.protected:
        return KEEP, "protected"
    if any(fnmatch.fnmatchcase(facts.name, p) for p in keep_patterns):
        return KEEP, "matches a keep pattern"
    if facts.has_open_pr:
        return KEEP, "has an open pull request"
    if facts.age_days is None or facts.age_days < min_age_days:
        return KEEP, f"younger than {min_age_days:g} days"
    if facts.fully_merged is not True:
        return KEEP, "has changes not in the default branch"
    return DELETE, f"fully merged into {default_branch}"


def needs_merge_check(facts: BranchFacts, default_branch: str, min_age_days: float, keep_patterns: list[str]) -> bool:
    """True when only the (costly) merge check can still decide."""
    action, reason = decide(facts, default_branch, min_age_days, keep_patterns)
    return action == KEEP and reason == "has changes not in the default branch"


GitRunner = Callable[[list[str]], subprocess.CompletedProcess]


def run_git(args: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], capture_output=True, text=True, check=False)


class GitRepo:
    def __init__(self, runner: GitRunner = run_git, remote: str = "origin"):
        self._git = runner
        self._remote = remote

    def _out(self, args: list[str]) -> str:
        result = self._git(args)
        if result.returncode != 0:
            raise GitError(f"git {' '.join(args[:2])} failed: {result.stderr.strip()[:300]}")
        return result.stdout.strip()

    def fetch(self) -> None:
        self._out(["fetch", "--prune", "--quiet", self._remote, f"+refs/heads/*:refs/remotes/{self._remote}/*"])

    def ref(self, branch: str) -> str:
        return f"refs/remotes/{self._remote}/{branch}"

    def has_ref(self, branch: str) -> bool:
        return self._git(["rev-parse", "--verify", "--quiet", self.ref(branch)]).returncode == 0

    def tip_epoch(self, branch: str) -> int:
        return int(self._out(["log", "-1", "--format=%ct", self.ref(branch)]))

    def fully_merged(self, branch: str, default_branch: str) -> bool:
        """True when merging ``branch`` into the default branch changes nothing."""
        base = self.ref(default_branch)
        base_tree = self._out(["rev-parse", f"{base}^{{tree}}"])
        result = self._git(["merge-tree", "--write-tree", base, self.ref(branch)])
        if result.returncode == 1:  # conflicts: the branch has different work
            return False
        if result.returncode != 0:
            raise GitError(f"git merge-tree failed for {branch}: {result.stderr.strip()[:300]}")
        return result.stdout.split("\n", 1)[0].strip() == base_tree


def list_paged(client: GitHubClient, path: str) -> list[dict]:
    items: list[dict] = []
    for page in range(1, MAX_PAGES + 1):
        batch = client.call("GET", f"{path}{'&' if '?' in path else '?'}per_page=100&page={page}").json()
        items.extend(batch or [])
        if not batch or len(batch) < 100:
            return items
    raise GitHubApiError(f"more than {MAX_PAGES} pages from {path}; refusing to guess")


def open_pr_heads(client: GitHubClient, repository: str) -> set[str]:
    heads = set()
    for pr in list_paged(client, "/pulls?state=open"):
        head = pr.get("head") or {}
        if ((head.get("repo") or {}).get("full_name") or "").lower() == repository.lower():
            heads.add(head.get("ref", ""))
    return heads


def delete_branch(client: GitHubClient, branch: str) -> str:
    # 422/404: already gone (e.g. GitHub's own "delete head branch" setting won the race).
    response = client.call("DELETE", f"/git/refs/heads/{quote(branch, safe='/')}", ok=(204, 404, 422))
    return "deleted" if response.status == 204 else "already gone"


@dataclass
class Options:
    repository: str
    token: str
    api_url: str
    min_age_days: float
    keep_patterns: list[str]
    only_branch: str | None
    dry_run: bool
    fetch: bool = True


def sweep(opts: Options, client: GitHubClient, git: GitRepo, now: float) -> list[tuple[str, str, str]]:
    """Return rows (branch, action, reason). Deletes unless dry-run."""
    repo = client.call("GET", "").json()
    default_branch = repo["default_branch"]
    branches = list_paged(client, "/branches")
    if opts.only_branch:
        branches = [b for b in branches if b["name"] == opts.only_branch]
    pr_heads = open_pr_heads(client, opts.repository)
    if opts.fetch:
        git.fetch()
    rows = []
    for branch in branches:
        name = branch["name"]
        facts = BranchFacts(name, bool(branch.get("protected")), name in pr_heads, None, None)
        checkable = name != default_branch and BRANCH_PATTERN.fullmatch(name)
        if checkable and not git.has_ref(name):
            rows.append((name, KEEP, "not in the local clone (created or deleted meanwhile)"))
            continue
        if checkable:
            facts = replace(facts, age_days=(now - git.tip_epoch(name)) / SECONDS_PER_DAY)
        if needs_merge_check(facts, default_branch, opts.min_age_days, opts.keep_patterns):
            facts = replace(facts, fully_merged=git.fully_merged(name, default_branch))
        action, reason = decide(facts, default_branch, opts.min_age_days, opts.keep_patterns)
        if action == DELETE:
            reason = f"{reason}; {'dry run' if opts.dry_run else delete_branch(client, name)}"
        rows.append((name, action, reason))
    return rows


def render(rows: list[tuple[str, str, str]], dry_run: bool) -> str:
    deleted = sum(1 for _, action, _ in rows if action == DELETE)
    verb = "Would delete" if dry_run else "Deleted"
    lines = [
        f"## Branch cleanup: {verb.lower()} {deleted} of {len(rows)} branches",
        "",
        "| Branch | Action | Reason |",
        "|---|---|---|",
    ]
    lines += [f"| `{name}` | {action} | {reason} |" for name, action, reason in sorted(rows)]
    return "\n".join(lines) + "\n"


def parse_options(argv: list[str], env: dict[str, str]) -> Options:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--min-age-days", type=float, default=3.0)
    parser.add_argument("--keep", action="append", default=[], help="fnmatch pattern; repeatable")
    parser.add_argument("--branch", help="only consider this branch (used after a PR merge)")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument(
        "--no-fetch", action="store_true", help="branches are already fetched (actions/checkout fetch-depth: 0)"
    )
    args = parser.parse_args(argv)
    repository = env.get("GITHUB_REPOSITORY", "")
    token = env.get("GITHUB_TOKEN", "")
    if not REPOSITORY_PATTERN.fullmatch(repository):
        raise CleanupInputError("GITHUB_REPOSITORY must be owner/name")
    if not token:
        raise CleanupInputError("GITHUB_TOKEN is required (listing branches needs the API)")
    if args.min_age_days < 0:
        raise CleanupInputError("--min-age-days must be >= 0")
    if args.branch is not None and not BRANCH_PATTERN.fullmatch(args.branch):
        raise CleanupInputError("--branch has unexpected characters")
    return Options(
        repository,
        token,
        env.get("GITHUB_API_URL", DEFAULT_API_URL),
        args.min_age_days,
        args.keep,
        args.branch,
        args.dry_run,
        not args.no_fetch,
    )


def main(argv: list[str] | None = None, env: dict[str, str] | None = None) -> int:
    env = dict(os.environ) if env is None else env
    try:
        opts = parse_options(sys.argv[1:] if argv is None else argv, env)
    except CleanupInputError as exc:
        print(f"branch-cleanup: {exc}", file=sys.stderr)
        return EXIT_BAD_INPUT
    client = GitHubClient(make_requester(), opts.api_url, opts.repository, opts.token)
    try:
        rows = sweep(opts, client, GitRepo(), time.time())
    except (GitHubApiError, GitError) as exc:
        print(f"branch-cleanup: {exc}", file=sys.stderr)
        return EXIT_ERROR
    report = render(rows, opts.dry_run)
    print(report)
    summary = env.get("GITHUB_STEP_SUMMARY")
    if summary:
        with Path(summary).open("a", encoding="utf-8") as handle:
            handle.write(report)
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
