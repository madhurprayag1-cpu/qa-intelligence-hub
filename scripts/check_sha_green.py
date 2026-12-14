"""Gate a production promotion on green CI for the exact commit being promoted.

Exits 0 only when every required check has a completed, successful GitHub
Actions check run on the given commit SHA. Run it before promoting a
deployment to production (see docs/DEPLOYMENT.md, "Promoting to production"),
so a red ``main`` is never shipped.

Usage::

    GITHUB_TOKEN=... python scripts/check_sha_green.py \\
        --repo madhurprayag1-cpu/qa-intelligence-hub --sha <40-char commit SHA>

Rules:
- The SHA must be a full 40-character commit SHA: a branch name or short SHA
  could resolve to a different commit than the one being promoted.
- Only check runs created by the GitHub Actions app count, so another app
  cannot satisfy a gate by posting a check with the same name.
- When a check name has several runs on the SHA (a re-run, or the same job
  in two workflow runs), the newest one decides. A re-run that failed after
  an earlier success therefore blocks the promotion.
- ``completed`` with conclusion ``success`` is the only passing state;
  queued, in progress, skipped, neutral, cancelled, failure and missing all
  block.

Exit codes: 0 all required checks green, 1 at least one required check is
missing, pending or not successful, 2 bad input or a GitHub API error.

Stdlib only; needs a token with read access to checks (``GITHUB_TOKEN`` or
``GH_TOKEN``). The token is sent only to the GitHub API and never printed.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple
from urllib.parse import urlsplit

# The checks a production promotion requires. Check-run names come from the
# workflow job ids (the jobs set no ``name:``); a matrix job adds its matrix
# value in parentheses. tests/unit/test_check_sha_green.py fails if a job is
# renamed or its matrix changes, so this list cannot drift silently.
#   .github/workflows/ci.yml            jobs backend, frontend, e2e, checkpoint
#   .github/workflows/supply-chain.yml  job sbom-and-scan, matrix image [backend, frontend]
REQUIRED_CHECKS: Tuple[str, ...] = (
    "backend",
    "frontend",
    "e2e",
    "checkpoint",
    "sbom-and-scan (backend)",
    "sbom-and-scan (frontend)",
)
GITHUB_ACTIONS_APP = "github-actions"
DEFAULT_API_URL = "https://api.github.com"
PER_PAGE = 100
MAX_PAGES = 20
USER_AGENT = "qa-intelligence-hub-check-sha-green/1"
_SHA = re.compile(r"[0-9a-f]{40}")
_REPO = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+")


class GateInputError(ValueError):
    """Input or API answer that cannot be evaluated (exit 2)."""


@dataclass(frozen=True)
class CheckState:
    name: str
    ok: bool
    detail: str


# (status code, parsed JSON body) for one GET; raises GateInputError on network errors.
HttpGet = Callable[[str, Dict[str, str]], Tuple[int, Any]]


def http_get(url: str, headers: Dict[str, str], timeout_s: float = 20.0) -> Tuple[int, Any]:
    request = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with urllib.request.urlopen(request, timeout=timeout_s) as response:
            status, raw = response.status, response.read()
    except urllib.error.HTTPError as exc:
        status, raw = exc.code, (exc.read() if exc.fp else b"")
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise GateInputError(f"GitHub API request failed: {type(exc).__name__}: "
                             f"{getattr(exc, 'reason', exc)}") from exc
    try:
        return status, json.loads(raw.decode("utf-8")) if raw else None
    except (UnicodeDecodeError, json.JSONDecodeError):
        return status, None


def validate_inputs(repo: str, sha: str, api_url: str) -> Tuple[str, str, str]:
    repo, sha = repo.strip(), sha.strip().lower()
    if not _REPO.fullmatch(repo):
        raise GateInputError(f"--repo must be owner/name, got {repo!r}")
    if not _SHA.fullmatch(sha):
        raise GateInputError(f"--sha must be a full 40-character commit SHA, got {sha!r}")
    parts = urlsplit(api_url.strip())
    if parts.scheme != "https" or not parts.hostname or parts.query or parts.fragment:
        raise GateInputError(f"GitHub API URL must be https without a query, got {api_url!r}")
    return repo, sha, api_url.strip().rstrip("/")


def list_check_runs(api_url: str, repo: str, sha: str, token: str,
                    get: HttpGet = http_get) -> List[Dict[str, Any]]:
    """Every check run on ``sha`` (all pages, ``filter=all`` so re-runs are seen)."""
    headers = {
        "Accept": "application/vnd.github+json",
        "Authorization": f"Bearer {token}",
        "User-Agent": USER_AGENT,
        "X-GitHub-Api-Version": "2022-11-28",
    }
    runs: List[Dict[str, Any]] = []
    for page in range(1, MAX_PAGES + 1):
        url = (f"{api_url}/repos/{repo}/commits/{sha}/check-runs"
               f"?filter=all&per_page={PER_PAGE}&page={page}")
        status, body = get(url, headers)
        if status != 200 or not isinstance(body, dict):
            message = body.get("message") if isinstance(body, dict) else None
            raise GateInputError(f"GitHub API answered {status} for the check runs of {sha}"
                                 + (f": {message}" if message else ""))
        batch = body.get("check_runs")
        if not isinstance(batch, list):
            raise GateInputError("GitHub API answer has no check_runs list")
        runs.extend(run for run in batch if isinstance(run, dict))
        total = body.get("total_count")
        if not batch or len(batch) < PER_PAGE or (isinstance(total, int) and len(runs) >= total):
            return runs
    raise GateInputError(f"more than {MAX_PAGES * PER_PAGE} check runs on {sha}; refusing to guess")


def _is_actions_run(run: Dict[str, Any]) -> bool:
    app = run.get("app")
    return isinstance(app, dict) and app.get("slug") == GITHUB_ACTIONS_APP


def _sort_key(run: Dict[str, Any]) -> Tuple[int, str]:
    # Check-run ids only grow, and a queued re-run may have no started_at yet.
    run_id = run.get("id")
    return (run_id if isinstance(run_id, int) else -1, str(run.get("started_at") or ""))


def evaluate(runs: Iterable[Dict[str, Any]], required: Sequence[str] = REQUIRED_CHECKS) -> List[CheckState]:
    """One state per required check: the newest GitHub Actions run with that name decides."""
    by_name: Dict[str, List[Dict[str, Any]]] = {}
    for run in runs:
        if _is_actions_run(run) and isinstance(run.get("name"), str):
            by_name.setdefault(run["name"], []).append(run)
    states = []
    for name in required:
        candidates = by_name.get(name)
        if not candidates:
            states.append(CheckState(name, False, "no GitHub Actions check run on this SHA"))
            continue
        newest = max(candidates, key=_sort_key)
        status, conclusion = newest.get("status"), newest.get("conclusion")
        ok = status == "completed" and conclusion == "success"
        detail = f"{status}/{conclusion}" if status == "completed" else str(status)
        if len(candidates) > 1:
            detail += f" (newest of {len(candidates)} runs)"
        states.append(CheckState(name, ok, detail))
    return states


def render(sha: str, states: Sequence[CheckState]) -> str:
    green = bool(states) and all(state.ok for state in states)
    lines = [f"{'GREEN' if green else 'NOT GREEN'}: required checks on {sha}"]
    lines += [f"  [{'ok' if s.ok else 'BLOCK'}] {s.name}: {s.detail}" for s in states]
    if not green:
        lines.append("Do not promote this SHA: every required check must have completed with success.")
    return "\n".join(lines)


def main(argv: Optional[List[str]] = None, get: HttpGet = http_get,
         environ: Optional[Dict[str, str]] = None) -> int:
    environ = dict(os.environ if environ is None else environ)
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--repo", default=environ.get("GITHUB_REPOSITORY", ""),
                        help="owner/name (default: $GITHUB_REPOSITORY)")
    parser.add_argument("--sha", required=True, help="full 40-character commit SHA to promote")
    parser.add_argument("--require", action="append", metavar="CHECK",
                        help="required check-run name; repeat to replace the default list")
    parser.add_argument("--api-url", default=environ.get("GITHUB_API_URL") or DEFAULT_API_URL)
    args = parser.parse_args(argv)

    token = environ.get("GITHUB_TOKEN") or environ.get("GH_TOKEN") or ""
    try:
        repo, sha, api_url = validate_inputs(args.repo, args.sha, args.api_url)
        if not token:
            raise GateInputError("set GITHUB_TOKEN (or GH_TOKEN) to a token that can read checks")
        required = tuple(dict.fromkeys(args.require or REQUIRED_CHECKS))
        states = evaluate(list_check_runs(api_url, repo, sha, token, get), required)
    except GateInputError as exc:
        print(f"check-sha-green: {exc}", file=sys.stderr)
        return 2
    print(render(sha, states))
    return 0 if all(state.ok for state in states) else 1


if __name__ == "__main__":
    sys.exit(main())
