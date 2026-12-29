"""Point the production domain at the Vercel build of one exact commit, or back again.

Used by .github/workflows/release-production.yml after CI is green on the commit
and the production database is migrated (docs/DEPLOYMENT.md, section 7).

    python scripts/vercel_release.py promote --sha <40-char commit SHA>
    python scripts/vercel_release.py rollback --to dpl_<prior> --expected-candidate dpl_<target>
        --expected-previous-sha <prior SHA> --expected-candidate-sha <target SHA>

``promote`` waits for the production build of that SHA, records what production
serves now (``previous_id`` and ``previous_sha`` in ``$GITHUB_OUTPUT``), then
promotes. The outputs are written before the promotion, so a rollback target
always exists. ``rollback`` reconciles the live alias with both recorded deployment identities;
only the exact candidate may be replaced by the exact READY previous build.
The caller must establish previous-build health by revision-bound smoke before
promotion and verify it again after rollback; READY alone is not health evidence.

Nothing is built or uploaded here. The smoke checks, not this script, decide
whether production really serves the commit.

Exit codes: 0 done, 1 no usable build for the commit, 2 bad input or an API error.
Stdlib only. The token (``VERCEL_TOKEN``) goes only to the Vercel API and is
never printed.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable, Dict, List, Optional, Tuple

API = "https://api.vercel.com"
WAITING = {"BUILDING", "INITIALIZING", "QUEUED"}
_SHA = re.compile(r"[0-9a-f]{40}")
_DEPLOYMENT = re.compile(r"dpl_[A-Za-z0-9]{10,64}")
_DOMAIN = re.compile(r"[a-z0-9-]+(\.[a-z0-9-]+)+")

# (method, url, token) -> (status code, parsed JSON body or None)
Http = Callable[[str, str, str], Tuple[int, Any]]


class ReleaseError(Exception):
    """Bad input or an API answer that cannot be used (exit 2)."""


class NoBuildError(Exception):
    """The commit has no production build that can be promoted (exit 1)."""


def http(method: str, url: str, token: str) -> Tuple[int, Any]:
    request = urllib.request.Request(
        url,
        method=method,
        data=b"{}" if method == "POST" else None,
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            status, raw = response.status, response.read()
    except urllib.error.HTTPError as exc:
        status, raw = exc.code, b""
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise ReleaseError(f"Vercel API request failed: {type(exc).__name__}") from exc
    try:
        return status, json.loads(raw) if raw else None
    except ValueError:
        return status, None


class Vercel:
    def __init__(self, environ: Dict[str, str], call: Http) -> None:
        missing = [k for k in ("VERCEL_TOKEN", "VERCEL_PROJECT_ID", "VERCEL_TEAM_ID") if not environ.get(k)]
        if missing:
            raise ReleaseError("not set: " + ", ".join(missing))
        self._token = environ["VERCEL_TOKEN"]
        self._project = environ["VERCEL_PROJECT_ID"]
        self._team = environ["VERCEL_TEAM_ID"]
        self._call = call

    def _request(self, method: str, path: str, ok: Tuple[int, ...], **query: str) -> Any:
        url = f"{API}{path}?{urllib.parse.urlencode({'teamId': self._team, **query})}"
        status, body = self._call(method, url, self._token)
        if status not in ok:
            raise ReleaseError(f"Vercel API answered {status} for {method} {path}")
        return body

    def build_of(self, sha: str) -> Optional[Dict[str, Any]]:
        """The newest production-target deployment built from exactly ``sha``."""
        body = self._request(
            "GET", "/v7/deployments", (200,), projectId=self._project, sha=sha, target="production", limit="20"
        )
        found = body.get("deployments") if isinstance(body, dict) else None
        if not isinstance(found, list):
            raise ReleaseError("Vercel API answer has no deployments list")
        exact = [
            d for d in found if (d.get("meta") or {}).get("githubCommitSha") == sha and d.get("target") == "production"
        ]
        return max(exact, key=lambda d: d.get("created") or 0, default=None)

    def serving(self, domain: str) -> Tuple[str, str]:
        """(deployment id, commit SHA) behind the production domain."""
        body = self._request("GET", f"/v13/deployments/{domain}", (200,))
        body = body if isinstance(body, dict) else {}
        deployment, sha = str(body.get("id") or ""), str((body.get("meta") or {}).get("githubCommitSha") or "")
        if not _DEPLOYMENT.fullmatch(deployment) or not _SHA.fullmatch(sha):
            raise ReleaseError(f"cannot tell what {domain} serves now, so there is no rollback target")
        return deployment, sha

    def require_ready(self, deployment: str, sha: str) -> None:
        """Verify the immutable deployment is a READY production build of this project."""
        body = self._request("GET", f"/v13/deployments/{deployment}", (200,))
        if (
            not isinstance(body, dict)
            or body.get("id") != deployment
            or body.get("projectId") != self._project
            or body.get("target") != "production"
            or body.get("readyState") != "READY"
            or (body.get("meta") or {}).get("githubCommitSha") != sha
        ):
            raise ReleaseError("recorded deployment is not an exact READY production build of this project")

    def reconcile_rollback(self, domain: str, previous: Tuple[str, str], candidate: Tuple[str, str]) -> bool:
        """Return True if a rollback was requested; False if already serving previous.

        No mutating retry after an ambiguous response. A separate revision-bound
        smoke must establish restoration (or alert if the alias changes again).
        """
        current = self.serving(domain)
        if current not in (previous, candidate):
            raise ReleaseError("production alias is neither recorded deployment; rollback blocked")
        self.require_ready(*previous)
        if current == previous:
            if self.serving(domain) != previous:
                raise ReleaseError("production alias changed during rollback reconciliation")
            return False
        if self.serving(domain) != candidate:
            raise ReleaseError("production alias changed during rollback reconciliation")
        try:
            self.promote(previous[0])
        except ReleaseError:
            if self.serving(domain) != previous:
                raise ReleaseError("rollback request outcome uncertain; no mutation retried") from None
        return True

    def promote(self, deployment: str) -> None:
        self._request("POST", f"/v10/projects/{self._project}/promote/{deployment}", (201, 202))


def wait_for_build(vercel: Vercel, sha: str, polls: int, interval_s: float, sleep: Callable[[float], None]) -> str:
    state = "not found"
    for attempt in range(polls):
        if attempt:
            sleep(interval_s)
        build = vercel.build_of(sha)
        state = str((build or {}).get("readyState") or (build or {}).get("state") or "not found")
        if build and state == "READY":
            deployment = str(build.get("uid") or "")
            if not _DEPLOYMENT.fullmatch(deployment):
                raise ReleaseError("Vercel API answer has no usable deployment id")
            return deployment
        if build and state not in WAITING:
            break
    raise NoBuildError(f"no READY production build of {sha} (last state: {state})")


def write_outputs(path: str, values: Dict[str, str]) -> None:
    if path:
        with open(path, "a", encoding="utf-8") as handle:
            handle.writelines(f"{key}={value}\n" for key, value in values.items())


def main(
    argv: Optional[List[str]] = None,
    call: Http = http,
    environ: Optional[Dict[str, str]] = None,
    sleep: Callable[[float], None] = time.sleep,
) -> int:
    environ = dict(os.environ if environ is None else environ)
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    promote = commands.add_parser("promote")
    promote.add_argument("--sha", required=True)
    promote.add_argument("--domain", default=environ.get("PRODUCTION_DOMAIN", ""))
    promote.add_argument("--polls", type=int, default=60)
    promote.add_argument("--interval", type=float, default=15.0)
    promote.add_argument("--deployment", help="immutable READY deployment selected by preflight")
    promote.add_argument("--expected-previous", help="serving deployment recorded before migration")
    preflight = commands.add_parser("preflight")
    preflight.add_argument("--sha", required=True)
    preflight.add_argument("--domain", default=environ.get("PRODUCTION_DOMAIN", ""))
    preflight.add_argument("--polls", type=int, default=60)
    preflight.add_argument("--interval", type=float, default=15.0)
    rollback = commands.add_parser("rollback")
    rollback.add_argument("--to", required=True)
    rollback.add_argument("--domain", default=environ.get("PRODUCTION_DOMAIN", ""))
    rollback.add_argument("--expected-candidate")
    rollback.add_argument("--expected-previous-sha")
    rollback.add_argument("--expected-candidate-sha")
    args = parser.parse_args(argv)
    try:
        if args.command == "rollback":
            if not _DEPLOYMENT.fullmatch(args.to):
                raise ReleaseError("--to must be a Vercel deployment id (dpl_...)")
            if not _DOMAIN.fullmatch(args.domain):
                raise ReleaseError("--domain (or PRODUCTION_DOMAIN) must be a host name")
            if not _DEPLOYMENT.fullmatch(args.expected_candidate or ""):
                raise ReleaseError("--expected-candidate must be a Vercel deployment id")
            if not _SHA.fullmatch(args.expected_previous_sha or "") or not _SHA.fullmatch(
                args.expected_candidate_sha or ""
            ):
                raise ReleaseError("rollback requires both exact recorded commit SHAs")
            if args.to == args.expected_candidate and args.expected_previous_sha != args.expected_candidate_sha:
                raise ReleaseError("rollback deployment identities are contradictory")
            requested = Vercel(environ, call).reconcile_rollback(
                args.domain,
                (args.to, args.expected_previous_sha),
                (args.expected_candidate, args.expected_candidate_sha),
            )
            if requested:
                print(f"Rollback requested for {args.to}; revision smoke must verify restoration.")
            else:
                print(f"Alias already serves {args.to}; no mutation; revision smoke must verify health.")
            return 0
        if not _SHA.fullmatch(args.sha):
            raise ReleaseError("--sha must be a full 40-character lowercase commit SHA")
        if not _DOMAIN.fullmatch(args.domain):
            raise ReleaseError("--domain (or PRODUCTION_DOMAIN) must be a host name")
        vercel = Vercel(environ, call)
        target = wait_for_build(vercel, args.sha, args.polls, args.interval, sleep)
        previous_id, previous_sha = vercel.serving(args.domain)
        if args.command == "preflight":
            vercel.require_ready(previous_id, previous_sha)
            if vercel.serving(args.domain) != (previous_id, previous_sha):
                raise ReleaseError("production alias changed during preflight")
            write_outputs(
                environ.get("GITHUB_OUTPUT", ""),
                {"target_id": target, "previous_id": previous_id, "previous_sha": previous_sha},
            )
            print(f"READY preflight: {target} ({args.sha}); previous {previous_id} ({previous_sha}).")
            return 0
        if args.deployment is not None and args.deployment != target:
            raise ReleaseError("READY candidate deployment changed since preflight")
        if args.expected_previous is not None and args.expected_previous != previous_id and previous_id != target:
            raise ReleaseError("production alias changed since preflight")
        if previous_id == target:
            print(f"Production already serves {args.sha}; nothing to promote.")
            return 0
        write_outputs(environ.get("GITHUB_OUTPUT", ""), {"previous_id": previous_id, "previous_sha": previous_sha})
        vercel.promote(target)
        print(f"Promoted {target} ({args.sha}); before: {previous_id} ({previous_sha}).")
        return 0
    except NoBuildError as exc:
        print(f"vercel-release: {exc}", file=sys.stderr)
        return 1
    except ReleaseError as exc:
        print(f"vercel-release: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
