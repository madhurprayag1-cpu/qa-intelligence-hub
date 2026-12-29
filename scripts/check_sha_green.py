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
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple
from urllib.parse import urlsplit

# The checks a production promotion requires. Check-run names come from the
# workflow job ids (the jobs set no ``name:``); a matrix job adds its matrix
# value in parentheses. tests/unit/test_check_sha_green.py fails if a job is
# renamed or its matrix changes, so this list cannot drift silently.
# All 14 protected-main checks plus four strict browser jobs, bound to their
# source workflows. Do not substitute scheduled evidence from another SHA.
CHECK_WORKFLOWS: Dict[str, str] = {
    **{name: "ci.yml" for name in ("backend", "frontend", "e2e", "checkpoint", "security", "regression-fast-lane")},
    **{name: "supply-chain.yml" for name in ("workflow-lint", "sbom-and-scan (backend)", "sbom-and-scan (frontend)")},
    "catalog": "evidence-check.yml",
    "ruff": "lint-python.yml",
    "mypy": "lint-python.yml",
    "Analyze (python)": "codeql.yml",
    "Analyze (javascript-typescript)": "codeql.yml",
    **{
        f"E2E ({name})": "nightly-cross-browser.yml" for name in ("firefox", "webkit", "mobile-chrome", "mobile-safari")
    },
}
REQUIRED_CHECKS: Tuple[str, ...] = tuple(CHECK_WORKFLOWS)
STAGING_CHECK = "Staging release rehearsal"
STAGING_REQUIRED_STEPS = (
    "Validate distinct staging target",
    "Verify previous healthy staging revision",
    "Rehearse synthetic PostgreSQL migrations",
    "Deploy exact candidate to staging",
    "Force staging smoke failure",
    "Restore recorded staging revision",
    "Verify restored staging revision and health",
)
BROWSER_PROJECTS = ("firefox", "webkit", "mobile-chrome", "mobile-safari")
MAX_AGE = timedelta(hours=24)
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
        raise GateInputError(f"GitHub API request failed: {type(exc).__name__}: {getattr(exc, 'reason', exc)}") from exc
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


def list_check_runs(api_url: str, repo: str, sha: str, token: str, get: HttpGet = http_get) -> List[Dict[str, Any]]:
    """Every check run on ``sha`` (all pages, ``filter=all`` so re-runs are seen)."""
    headers = {
        "Accept": "application/vnd.github+json",
        "Authorization": f"Bearer {token}",
        "User-Agent": USER_AGENT,
        "X-GitHub-Api-Version": "2022-11-28",
    }
    runs: List[Dict[str, Any]] = []
    for page in range(1, MAX_PAGES + 1):
        url = f"{api_url}/repos/{repo}/commits/{sha}/check-runs?filter=all&per_page={PER_PAGE}&page={page}"
        status, body = get(url, headers)
        if status != 200 or not isinstance(body, dict):
            message = body.get("message") if isinstance(body, dict) else None
            raise GateInputError(
                f"GitHub API answered {status} for the check runs of {sha}" + (f": {message}" if message else "")
            )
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


def candidate_manifest(
    runs: Iterable[Dict[str, Any]],
    sha: str,
    repo: str,
    workflow_run: Callable[[int], Dict[str, Any]],
    now: Optional[datetime] = None,
) -> Dict[str, Any]:
    """Fail closed unless the newest checks have fresh, exact-revision workflow provenance."""
    now = now or datetime.now(timezone.utc)
    runs = tuple(runs)
    evidence: Dict[str, Any] = {}
    errors = []
    browser_run_ids = set()
    for name, workflow in CHECK_WORKFLOWS.items():
        considered = [r for r in runs if _is_actions_run(r) and r.get("name") == name]
        if not considered:
            errors.append(f"{name}: missing")
            continue
        newest = max(considered, key=_sort_key)
        try:
            run_id = newest["id"]
            if (
                type(run_id) is not int
                or run_id <= 0
                or newest.get("head_sha") != sha
                or (newest.get("app") or {}).get("id") != 15368
            ):
                raise ValueError("missing identity or wrong revision")
            if newest.get("status") != "completed" or newest.get("conclusion") != "success":
                raise ValueError(f"{newest.get('status')}/{newest.get('conclusion')}")
            completed = datetime.fromisoformat(newest["completed_at"].replace("Z", "+00:00"))
            if completed.tzinfo is None or not timedelta(0) <= now - completed <= MAX_AGE:
                raise ValueError("stale, future or malformed timestamp")
            url = newest.get("details_url", "")
            match = re.fullmatch(rf"https://github\.com/{re.escape(repo)}/actions/runs/(\d+)/job/{run_id}", url)
            if not match:
                raise ValueError("untrusted workflow provenance URL")
            metadata = workflow_run(int(match.group(1)))
            if (
                metadata.get("path") != f".github/workflows/{workflow}"
                or metadata.get("head_sha") != sha
                or metadata.get("head_branch") != "main"
                or (metadata.get("repository") or {}).get("full_name") != repo
            ):
                raise ValueError("wrong source workflow or revision")
            if workflow == "nightly-cross-browser.yml":
                browser_run_ids.add(int(match.group(1)))
            evidence[name] = {
                "status": newest["status"],
                "conclusion": newest["conclusion"],
                "check_run_id": run_id,
                "app_id": 15368,
                "workflow_path": metadata["path"],
                "workflow_run_id": int(match.group(1)),
                "head_sha": sha,
                "completed_at": completed.isoformat(),
            }
        except (KeyError, TypeError, ValueError, AttributeError) as exc:
            errors.append(f"{name}: {exc}")
    if len(browser_run_ids) != 1:
        errors.append("browser checks must be from one matrix run")
    return {
        "schema_version": 1,
        "candidate_sha": sha,
        "generated_at": now.isoformat(),
        "checks": evidence,
        "browser_projects": list(BROWSER_PROJECTS),
        "verdict": "NO_GO" if errors else "GO",
        "blockers": errors,
    }


def staging_gate(
    runs: Iterable[Dict[str, Any]],
    sha: str,
    repo: str,
    workflow_run: Callable[[int], Dict[str, Any]],
    workflow_job: Callable[[int], Dict[str, Any]],
    now: Optional[datetime] = None,
) -> CheckState:
    """Independent staging evidence. A mock or unconfigured/skipped job never passes."""
    now = now or datetime.now(timezone.utc)
    candidates = [r for r in runs if _is_actions_run(r) and r.get("name") == STAGING_CHECK]
    if not candidates:
        return CheckState(STAGING_CHECK, False, "missing authentic staging rehearsal")
    newest = max(candidates, key=_sort_key)
    try:
        job_id = newest["id"]
        if (
            type(job_id) is not int
            or job_id <= 0
            or newest.get("head_sha") != sha
            or (newest.get("app") or {}).get("id") != 15368
            or newest.get("status") != "completed"
            or newest.get("conclusion") != "success"
        ):
            raise ValueError("check identity, revision or completion is not successful")
        completed = datetime.fromisoformat(newest["completed_at"].replace("Z", "+00:00"))
        if completed.tzinfo is None or not timedelta(0) <= now - completed <= MAX_AGE:
            raise ValueError("staging evidence is stale, future or malformed")
        match = re.fullmatch(
            rf"https://github\.com/{re.escape(repo)}/actions/runs/(\d+)/job/{job_id}",
            newest.get("details_url", ""),
        )
        if not match:
            raise ValueError("untrusted staging check provenance")
        run_id = int(match.group(1))
        metadata = workflow_run(run_id)
        if (
            metadata.get("id") != run_id
            or metadata.get("name") != "Release Rehearsal"
            or metadata.get("path") != ".github/workflows/rehearse-release.yml"
            or metadata.get("head_sha") != sha
            or metadata.get("head_branch") != "main"
            or (metadata.get("repository") or {}).get("full_name") != repo
            or metadata.get("event") != "workflow_dispatch"
            or metadata.get("status") != "completed"
            or metadata.get("conclusion") != "success"
        ):
            raise ValueError("wrong trusted staging workflow, revision or completion")
        job = workflow_job(job_id)
        if (
            job.get("id") != job_id
            or job.get("run_id") != run_id
            or job.get("head_sha") != sha
            or job.get("name") != STAGING_CHECK
            or job.get("status") != "completed"
            or job.get("conclusion") != "success"
        ):
            raise ValueError("staging job provenance or completion is invalid")
        steps = job.get("steps")
        if not isinstance(steps, list) or not all(isinstance(step, dict) for step in steps):
            raise ValueError("actual staging step evidence is missing")
        # Each named operation must actually run and succeed, in order. A skipped
        # step or a duplicate name cannot stand in for successful staging proof.
        required_steps = [step for step in steps if step.get("name") in STAGING_REQUIRED_STEPS]
        if tuple(step["name"] for step in required_steps) != STAGING_REQUIRED_STEPS or any(
            step.get("status") != "completed" or step.get("conclusion") != "success" for step in required_steps
        ):
            raise ValueError("actual staging rehearsal steps did not all execute successfully in order")
        return CheckState(STAGING_CHECK, True, f"exact SHA staging workflow {run_id}, job {job_id}")
    except (KeyError, TypeError, ValueError, AttributeError) as exc:
        return CheckState(STAGING_CHECK, False, str(exc))


def render(sha: str, states: Sequence[CheckState]) -> str:
    green = bool(states) and all(state.ok for state in states)
    lines = [f"{'GREEN' if green else 'NOT GREEN'}: required checks on {sha}"]
    lines += [f"  [{'ok' if s.ok else 'BLOCK'}] {s.name}: {s.detail}" for s in states]
    if not green:
        lines.append("Do not promote this SHA: every required check must have completed with success.")
    return "\n".join(lines)


def main(argv: Optional[List[str]] = None, get: HttpGet = http_get, environ: Optional[Dict[str, str]] = None) -> int:
    environ = dict(os.environ if environ is None else environ)
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--repo", default=environ.get("GITHUB_REPOSITORY", ""), help="owner/name (default: $GITHUB_REPOSITORY)"
    )
    parser.add_argument("--sha", required=True, help="full 40-character commit SHA to promote")
    parser.add_argument(
        "--require",
        action="append",
        metavar="CHECK",
        help="required check-run name; repeat to replace the default list",
    )
    parser.add_argument("--api-url", default=environ.get("GITHUB_API_URL") or DEFAULT_API_URL)
    parser.add_argument("--manifest", type=Path, help="write exact-candidate release evidence JSON")
    parser.add_argument(
        "--require-staging", action="store_true", help="also require authentic exact-SHA staging rehearsal"
    )
    args = parser.parse_args(argv)

    token = environ.get("GITHUB_TOKEN") or environ.get("GH_TOKEN") or ""
    try:
        repo, sha, api_url = validate_inputs(args.repo, args.sha, args.api_url)
        if not token:
            raise GateInputError("set GITHUB_TOKEN (or GH_TOKEN) to a token that can read checks")
        if args.require_staging and args.require:
            raise GateInputError("--require-staging requires the complete default release gate")
        required = tuple(dict.fromkeys(args.require or REQUIRED_CHECKS))
        runs = list_check_runs(api_url, repo, sha, token, get)
        states = evaluate(runs, required)
        manifest = None
        if not args.require:
            cache: Dict[int, Dict[str, Any]] = {}

            def workflow_run(run_id: int) -> Dict[str, Any]:
                if run_id not in cache:
                    url = f"{api_url}/repos/{repo}/actions/runs/{run_id}"
                    status, body = get(
                        url,
                        {"Accept": "application/vnd.github+json", "Authorization": f"Bearer {token}"},
                    )
                    if status != 200 or not isinstance(body, dict):
                        raise GateInputError("unable to verify source workflow")
                    cache[run_id] = body
                return cache[run_id]

            manifest = candidate_manifest(runs, sha, repo, workflow_run)
            if args.require_staging:

                def workflow_job(job_id: int) -> Dict[str, Any]:
                    url = f"{api_url}/repos/{repo}/actions/jobs/{job_id}"
                    status, body = get(
                        url, {"Accept": "application/vnd.github+json", "Authorization": f"Bearer {token}"}
                    )
                    if status != 200 or not isinstance(body, dict):
                        raise GateInputError("unable to verify staging job")
                    return body

                staging = staging_gate(runs, sha, repo, workflow_run, workflow_job)
                states.append(staging)
                if not staging.ok:
                    manifest["verdict"] = "NO_GO"
                    manifest["blockers"].append(f"{staging.name}: {staging.detail}")
            if args.manifest:
                args.manifest.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
        elif args.manifest:
            raise GateInputError("--manifest requires the complete default release gate")
    except GateInputError as exc:
        print(f"check-sha-green: {exc}", file=sys.stderr)
        return 2
    if manifest and manifest["verdict"] != "GO":
        print("NOT GREEN: exact-candidate evidence incomplete")
        for blocker in manifest["blockers"]:
            print(f"  [BLOCK] {blocker}")
        return 1
    print(render(sha, states))
    return 0 if all(state.ok for state in states) else 1


if __name__ == "__main__":
    sys.exit(main())
