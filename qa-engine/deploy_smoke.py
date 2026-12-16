"""Post-deploy synthetic smoke checks against a deployed URL.

Runs the read-only GET checks of one profile in ``.qa/deploy-smoke.json``
against a deployment (for example the Vercel URL from a ``deployment_status``
event) and writes JSON and Markdown evidence. It answers "is what we just
deployed actually serving?", which green PR CI cannot: CI tests a local build,
not the live deployment.

Usage (see ``.github/workflows/post-deploy-smoke.yml``)::

    python qa-engine/deploy_smoke.py --base-url https://app.vercel.app \\
        --profile production --output-json smoke.json \\
        --output-markdown smoke.md

Deployed revision: ``--expected-revision`` (env ``SMOKE_EXPECTED_REVISION``)
makes the run fail with a ``deployed-revision`` result unless the ``revision``
field of ``GET /health`` matches it. ``--warn-revision`` (env
``SMOKE_WARN_REVISION``) only warns and sets ``revision_drift`` in the report.
The served value is always reported as ``served_revision``.
With ``--expected-revision`` the revision is checked BEFORE the other checks:
/health is read and, while it does not serve the expected commit, read again
(``--revision-polls`` times, ``--revision-poll-interval`` seconds apart; the
production domain can answer for a short while with the previous build after
a deploy or promotion). Only then do the checks run, and the /health response
of the checks themselves must still serve the expected commit, so the checks
never pass on whatever older build happened to answer. Every value read is
kept as ``revision_observations``.

Exit codes: 0 every check passed, 1 a check failed, 2 bad input (config,
profile or a URL that is not allowed).

Safety:
- Only GET requests, so it never changes deployed state.
- The base URL must be https and its host must fully match one of the
  config's ``allowed_host_patterns``: this project's own Vercel hosts, not
  any ``*.vercel.app`` (blocks SSRF via a forged URL).
- Redirects are not followed; a 3xx is reported as the status.
- No credentials or protection-bypass tokens are sent: a project-wide
  bypass token must never reach a preview that runs unmerged code.
- A body shorter than its ``Content-Length`` fails the request, so a
  truncated bundle is not reported healthy.
"""

from __future__ import annotations

import argparse
import http.client
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional
from urllib.parse import urljoin, urlsplit

DEFAULT_CONFIG = Path(__file__).resolve().parent.parent / ".qa" / "deploy-smoke.json"
SUPPORTED_SCHEMA = 1
USER_AGENT = "qa-intelligence-hub-deploy-smoke/1"
MAX_BODY_BYTES = 5_000_000
MAX_ASSETS = 5
ASSET_CONTENT_TYPES = {
    "js": ("application/javascript", "text/javascript"),
    "css": ("text/css",),
}
# Built Vite entry points referenced by index.html, e.g. /assets/index-abc123.js
ASSET_PATTERN = re.compile(r'(?:src|href)="(/assets/[A-Za-z0-9._-]+\.(?:js|css))"')
KNOWN_CHECK_KEYS = {
    "name",
    "path",
    "expect_status",
    "content_type",
    "json_equals",
    "json_list_min_items",
    "json_item_keys",
    "json_has_paths",
    "json_min_values",
    "body_contains",
    "headers_present",
    "headers_equal",
    "check_assets",
    "max_latency_ms",
    "blocking",
}
# Statuses worth retrying: a deployment that is still warming up or a
# transient edge error. 4xx responses are deterministic and fail at once.
RETRYABLE_STATUSES = {0, 502, 503, 504}
REVISION_PATH = "/health"
REVISION_CHECK_NAME = "deployed-revision"
UNKNOWN_REVISION = "unknown"
MIN_REVISION_PREFIX = 7
_REVISION_PATTERN = re.compile(r"[0-9a-f]{7,40}")


class SmokeConfigError(ValueError):
    """Input that cannot be evaluated (bad config, profile or URL)."""


@dataclass
class HttpResult:
    status: int
    headers: Dict[str, str]
    body: bytes
    latency_ms: float
    error: Optional[str] = None


@dataclass
class CheckResult:
    name: str
    url_path: str
    passed: bool
    status: int
    latency_ms: float
    attempts: int
    failures: List[str] = field(default_factory=list)
    # False only for a check marked "blocking": false in the config: its
    # failure is reported as a warning and never fails the run. Used while a
    # deployed behaviour change waits for the nightly promotion.
    blocking: bool = True


Fetcher = Callable[[str], HttpResult]


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D401
        return None


def make_fetcher(timeout_s: float) -> Fetcher:
    opener = urllib.request.build_opener(_NoRedirect())
    # identity encoding keeps Content-Length comparable with the bytes read.
    headers = {"User-Agent": USER_AGENT, "Accept": "*/*", "Accept-Encoding": "identity"}

    def fetch(url: str) -> HttpResult:
        request = urllib.request.Request(url, headers=headers, method="GET")
        started = time.perf_counter()
        try:
            with opener.open(request, timeout=timeout_s) as response:
                body = response.read(MAX_BODY_BYTES)
                status = response.status
                raw_headers = response.headers
        except urllib.error.HTTPError as exc:  # non-2xx still has a response
            body = exc.read(MAX_BODY_BYTES) if exc.fp else b""
            status = exc.code
            raw_headers = exc.headers
        except (urllib.error.URLError, http.client.HTTPException, TimeoutError, OSError) as exc:
            # Network failure: reported as status 0 so it can be retried and
            # then fails the check; the reason is kept, never swallowed.
            reason = getattr(exc, "reason", exc)
            return HttpResult(0, {}, b"", _elapsed_ms(started), f"{type(exc).__name__}: {reason}")
        lowered = {k.lower(): v for k, v in (raw_headers.items() if raw_headers else [])}
        return HttpResult(status, lowered, body, _elapsed_ms(started), _incomplete_body(lowered, body))

    return fetch


def _incomplete_body(headers: Dict[str, str], body: bytes) -> Optional[str]:
    """Error text when fewer bytes arrived than Content-Length announced."""
    declared = headers.get("content-length", "")
    if not declared.isdigit() or headers.get("content-encoding", "identity") != "identity":
        return None
    if int(declared) > MAX_BODY_BYTES:
        return f"body of {declared} bytes exceeds the {MAX_BODY_BYTES}-byte limit"
    if len(body) < int(declared):
        return f"incomplete body: received {len(body)} of {declared} bytes"
    return None


def _elapsed_ms(started: float) -> float:
    return round((time.perf_counter() - started) * 1000, 1)


def load_profile(config_path: Path, profile: str) -> Dict[str, Any]:
    try:
        config = json.loads(config_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise SmokeConfigError(f"cannot read config {config_path}: {exc}") from exc
    if config.get("schema_version") != SUPPORTED_SCHEMA:
        raise SmokeConfigError(f"unsupported schema_version {config.get('schema_version')!r}")
    profiles = config.get("profiles") or {}
    if profile not in profiles:
        raise SmokeConfigError(f"unknown profile {profile!r}; known: {sorted(profiles)}")
    checks = profiles[profile].get("checks") or []
    if not checks:
        raise SmokeConfigError(f"profile {profile!r} has no checks")
    for check in checks:
        unknown = set(check) - KNOWN_CHECK_KEYS
        if unknown:
            raise SmokeConfigError(f"check {check.get('name')!r} has unknown keys {sorted(unknown)}")
        if not check.get("name") or not str(check.get("path", "")).startswith("/"):
            raise SmokeConfigError(f"check {check!r} needs a name and a path starting with /")
        if not isinstance(check.get("blocking", True), bool):
            raise SmokeConfigError(f"check {check.get('name')!r}: blocking must be true or false")
    patterns = config.get("allowed_host_patterns") or []
    if not patterns:
        raise SmokeConfigError("config needs allowed_host_patterns")
    for pattern in patterns:
        try:
            re.compile(pattern)
        except re.error as exc:
            raise SmokeConfigError(f"invalid allowed_host_patterns entry {pattern!r}: {exc}") from exc
    return {"checks": checks, "allowed_host_patterns": patterns}


def validate_base_url(base_url: str, allowed_patterns: List[str]) -> str:
    parts = urlsplit(base_url.strip())
    host = (parts.hostname or "").lower()
    if parts.scheme != "https":
        raise SmokeConfigError(f"base URL must use https, got {parts.scheme or 'none'!r}")
    if parts.username or parts.password or parts.query or parts.fragment:
        raise SmokeConfigError("base URL must not carry credentials, a query or a fragment")
    if parts.port is not None or not any(re.fullmatch(p, host) for p in allowed_patterns):
        raise SmokeConfigError(f"host {host!r} does not match allowed_host_patterns")
    return f"https://{parts.netloc}"


def _fetch_with_retry(
    fetch: Fetcher, url: str, attempts: int, delay_s: float, sleep: Callable[[float], None]
) -> tuple[HttpResult, int]:
    result = fetch(url)
    used = 1
    while result.status in RETRYABLE_STATUSES and used < attempts:
        sleep(delay_s * used)
        result = fetch(url)
        used += 1
    return result, used


def _parse_json(body: bytes, failures: List[str]) -> Any:
    try:
        data = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        failures.append(f"body is not valid JSON ({exc.__class__.__name__})")
        return None
    if data is None:
        # A literal `null` must not skip the configured assertions.
        failures.append("JSON body is null")
    return data


def _check_json(check: Dict[str, Any], body: bytes, failures: List[str]) -> None:
    json_keys = ("json_equals", "json_list_min_items", "json_item_keys", "json_has_paths", "json_min_values")
    if not any(key in check for key in json_keys):
        return
    data = _parse_json(body, failures)
    if data is None:
        return
    for key, expected in (check.get("json_equals") or {}).items():
        actual = data.get(key) if isinstance(data, dict) else None
        if actual != expected:
            failures.append(f"json {key!r} expected {expected!r}, got {actual!r}")
    if "json_list_min_items" in check:
        size = len(data) if isinstance(data, list) else -1
        if size < check["json_list_min_items"]:
            failures.append(
                f"expected a JSON list with >= {check['json_list_min_items']} items, got "
                f"{'non-list' if size < 0 else size}"
            )
    if check.get("json_item_keys") and isinstance(data, list):
        for index, item in enumerate(data):
            missing = [k for k in check["json_item_keys"] if not isinstance(item, dict) or k not in item]
            if missing:
                failures.append(f"item {index} is missing keys {missing}")
                break
    for key, minimum in (check.get("json_min_values") or {}).items():
        # A report that should carry data: the field must be a number >= minimum.
        actual = data.get(key) if isinstance(data, dict) else None
        if isinstance(actual, bool) or not isinstance(actual, (int, float)) or actual < minimum:
            failures.append(f"json {key!r} expected a number >= {minimum}, got {actual!r}")
    if check.get("json_has_paths"):
        paths = data.get("paths") if isinstance(data, dict) else None
        missing = [p for p in check["json_has_paths"] if not isinstance(paths, dict) or p not in paths]
        if missing:
            failures.append(f"OpenAPI paths missing {missing}")


def _check_response(check: Dict[str, Any], result: HttpResult) -> List[str]:
    failures: List[str] = []
    if result.error:
        return [f"request failed: {result.error}"]
    expected_status = check.get("expect_status", 200)
    if result.status != expected_status:
        failures.append(f"status {result.status}, expected {expected_status}")
        return failures  # body checks on the wrong status only add noise
    content_type = check.get("content_type")
    if content_type and not result.headers.get("content-type", "").startswith(content_type):
        failures.append(f"content-type {result.headers.get('content-type')!r}, expected {content_type!r}")
    text = result.body.decode("utf-8", errors="replace")
    for needle in check.get("body_contains") or []:
        if needle not in text:
            failures.append(f"body does not contain {needle!r}")
    for header in check.get("headers_present") or []:
        if not result.headers.get(header.lower()):
            failures.append(f"header {header!r} missing")
    for header, expected in (check.get("headers_equal") or {}).items():
        actual = result.headers.get(header.lower())
        if actual != expected:
            failures.append(f"header {header!r} is {actual!r}, expected {expected!r}")
    _check_json(check, result.body, failures)
    max_latency = check.get("max_latency_ms")
    if max_latency is not None and result.latency_ms > max_latency:
        failures.append(f"latency {result.latency_ms} ms > {max_latency} ms")
    return failures


def _check_assets(
    base_url: str, html: bytes, fetch: Fetcher, attempts: int, delay_s: float, sleep: Callable[[float], None]
) -> List[str]:
    """Each built JS/CSS asset index.html references must be served (catches a broken build)."""
    assets = list(dict.fromkeys(ASSET_PATTERN.findall(html.decode("utf-8", errors="replace"))))
    if not assets:
        return ["index.html references no /assets/*.js or *.css bundle"]
    failures = []
    for asset in assets[:MAX_ASSETS]:
        result, _ = _fetch_with_retry(fetch, urljoin(base_url, asset), attempts, delay_s, sleep)
        if result.error or result.status != 200 or not result.body:
            failures.append(f"asset {asset} returned {result.error or result.status}")
            continue
        # A missing bundle can fall through to the SPA rewrite and come back
        # as 200 text/html, so the content type must match the asset kind.
        content_type = result.headers.get("content-type", "")
        expected = ASSET_CONTENT_TYPES[asset.rsplit(".", 1)[-1]]
        if not any(content_type.startswith(t) for t in expected):
            failures.append(
                f"asset {asset} served as {content_type or 'no content-type'!r}, expected one of {list(expected)}"
            )
    return failures


def run_checks(
    base_url: str,
    checks: List[Dict[str, Any]],
    fetch: Fetcher,
    attempts: int = 3,
    delay_s: float = 5.0,
    sleep: Callable[[float], None] = time.sleep,
    responses: Optional[Dict[str, HttpResult]] = None,
) -> List[CheckResult]:
    """Run each check; ``responses`` (if given) collects the last response per path."""
    results = []
    for check in checks:
        result, used = _fetch_with_retry(fetch, urljoin(base_url, check["path"]), attempts, delay_s, sleep)
        if responses is not None:
            responses[check["path"]] = result
        failures = _check_response(check, result)
        if not failures and check.get("check_assets"):
            failures.extend(_check_assets(base_url, result.body, fetch, attempts, delay_s, sleep))
        results.append(
            CheckResult(
                check["name"],
                check["path"],
                not failures,
                result.status,
                result.latency_ms,
                used,
                failures,
                blocking=check.get("blocking", True) is not False,
            )
        )
    return results


def served_revision(result: Optional[HttpResult]) -> str:
    """The ``revision`` field of a /health response, or ``"unknown"``.

    Only a commit-SHA-shaped value is reported, so arbitrary response text
    never reaches the evidence.
    """
    if result is None or result.error or result.status != 200:
        return UNKNOWN_REVISION
    try:
        data = json.loads(result.body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return UNKNOWN_REVISION
    value = data.get("revision") if isinstance(data, dict) else None
    value = value.strip().lower() if isinstance(value, str) else ""
    return value if _REVISION_PATTERN.fullmatch(value) else UNKNOWN_REVISION


def _normalize_expected(value: Optional[str]) -> str:
    value = (value or "").strip().lower()
    return "" if value == UNKNOWN_REVISION else value


def revisions_match(served: str, expected: str) -> bool:
    """Case-insensitive; a short SHA (>= 7 chars) may be a prefix of the full one."""
    served, expected = served.strip().lower(), expected.strip().lower()
    if served == UNKNOWN_REVISION or not served or not expected:
        return False
    if served == expected:
        return True
    if min(len(served), len(expected)) < MIN_REVISION_PREFIX:
        return False
    return served.startswith(expected) or expected.startswith(served)


def fetch_served_revision(
    base_url: str,
    responses: Dict[str, HttpResult],
    fetch: Fetcher,
    attempts: int = 3,
    delay_s: float = 5.0,
    sleep: Callable[[float], None] = time.sleep,
) -> str:
    """Reuse the /health response from the checks; fetch it once only if no check did."""
    result = responses.get(REVISION_PATH)
    if result is None:
        result, _ = _fetch_with_retry(fetch, urljoin(base_url, REVISION_PATH), attempts, delay_s, sleep)
    return served_revision(result)


def wait_for_revision(
    base_url: str,
    served: str,
    expected: Optional[str],
    fetch: Fetcher,
    polls: int,
    interval_s: float,
    attempts: int = 3,
    delay_s: float = 5.0,
    sleep: Optional[Callable[[float], None]] = None,
) -> tuple[str, List[str]]:
    """Re-poll /health until it serves ``expected`` or ``polls`` run out.

    Returns the last served value and every value seen (first one included).
    Nothing is polled when no revision is expected or the first value matches,
    so the assertion itself is unchanged: a mismatch still fails at the end.
    """
    sleep = sleep or time.sleep  # resolved per call so tests can patch time.sleep
    observations = [served]
    expected = _normalize_expected(expected)
    for _ in range(max(0, polls)):
        if not expected or revisions_match(served, expected):
            break
        sleep(interval_s)
        result, _used = _fetch_with_retry(fetch, urljoin(base_url, REVISION_PATH), attempts, delay_s, sleep)
        served = served_revision(result)
        observations.append(served)
    return served, observations


def revision_check(served: str, expected: Optional[str], polls: int = 1) -> Optional[CheckResult]:
    """A failing ``deployed-revision`` result on mismatch; None when it matches or nothing is expected."""
    expected = _normalize_expected(expected)
    if not expected or revisions_match(served, expected):
        return None
    message = f"production serves {served}, expected {expected}"
    if polls > 1:
        message += f" (after {polls} reads of {REVISION_PATH})"
    return CheckResult(REVISION_CHECK_NAME, REVISION_PATH, False, 0, 0.0, polls, [message])


def run_smoke(
    base_url: str,
    checks: List[Dict[str, Any]],
    fetch: Fetcher,
    expected: Optional[str],
    polls: int,
    interval_s: float,
    attempts: int = 3,
    delay_s: float = 5.0,
    sleep: Optional[Callable[[float], None]] = None,
) -> tuple[List[CheckResult], str, List[str]]:
    """Wait for the expected revision (if any), run the checks, then confirm the revision.

    Returns the check results (with a ``deployed-revision`` failure appended on
    mismatch), the revision the checks saw and every revision read in order.
    """
    sleep = sleep or time.sleep  # resolved per call so tests can patch time.sleep
    observations: List[str] = []
    if _normalize_expected(expected):
        first = fetch_served_revision(base_url, {}, fetch, attempts, delay_s, sleep)
        _served, observations = wait_for_revision(
            base_url, first, expected, fetch, polls, interval_s, attempts, delay_s, sleep
        )
    responses: Dict[str, HttpResult] = {}
    results = run_checks(base_url, checks, fetch, attempts, delay_s, sleep, responses=responses)
    # The revision the checks themselves were served (their /health response).
    served = fetch_served_revision(base_url, responses, fetch, attempts, delay_s, sleep)
    observations.append(served)
    mismatch = revision_check(served, expected, len(observations))
    if mismatch:
        results.append(mismatch)
    return results, served, observations


def build_report(
    base_url: str,
    profile: str,
    results: List[CheckResult],
    served: str = UNKNOWN_REVISION,
    expected_revision: Optional[str] = None,
    warn_revision: Optional[str] = None,
    revision_observations: Optional[List[str]] = None,
) -> Dict[str, Any]:
    # A failing non-blocking check is a warning: it is listed, never fails the run.
    passed = all(r.passed or not r.blocking for r in results) and bool(results)
    warn = _normalize_expected(warn_revision)
    return {
        "verdict": "PASS" if passed else "FAIL",
        "base_url": base_url,
        "profile": profile,
        # Revision and run come from the CI environment; missing evidence is
        # reported as "unknown", never assumed (AI Governance Addendum).
        "revision": os.environ.get("SMOKE_REVISION") or os.environ.get("GITHUB_SHA") or "unknown",
        # The commit the deployment itself reports on GET /health.
        "served_revision": served,
        # Each /health revision read, in order (only SHA-shaped values or "unknown").
        "revision_observations": list(revision_observations or [served]),
        "expected_revision": _normalize_expected(expected_revision) or None,
        "warn_revision": warn or None,
        # Informational only: never changes the verdict.
        "revision_drift": bool(warn) and not revisions_match(served, warn),
        "run_id": os.environ.get("GITHUB_RUN_ID", "local"),
        "environment": os.environ.get("SMOKE_ENVIRONMENT", "unknown"),
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "summary": {
            "total": len(results),
            "passed": sum(r.passed for r in results),
            "failed": sum(not r.passed and r.blocking for r in results),
            "warnings": sum(not r.passed and not r.blocking for r in results),
        },
        "checks": [asdict(r) for r in results],
    }


def render_markdown(report: Dict[str, Any]) -> str:
    icon = "✅" if report["verdict"] == "PASS" else "❌"
    lines = [
        f"## {icon} Post-deploy smoke: {report['verdict']}",
        "",
        f"- Target: `{report['base_url']}` (profile `{report['profile']}`, environment `{report['environment']}`)",
        f"- Revision: `{report['revision']}` · run `{report['run_id']}`",
        f"- Served revision: `{report['served_revision']}`"
        + (f" (expected `{report['expected_revision']}`)" if report.get("expected_revision") else "")
        + (
            f" · reads: {', '.join(report['revision_observations'])}"
            if len(report.get("revision_observations") or []) > 1
            else ""
        ),
        f"- Checks: {report['summary']['passed']}/{report['summary']['total']} passed"
        + (f" · {report['summary']['warnings']} non-blocking warning(s)" if report["summary"].get("warnings") else ""),
        "",
        "| Check | Path | Status | Latency (ms) | Attempts | Result |",
        "|---|---|---|---|---|---|",
    ]
    if report.get("revision_drift"):
        lines[-3:-3] = [
            f"- ⚠️ WARNING: production serves `{report['served_revision']}`, "
            f"latest is `{report['warn_revision']}` (revision drift; does not fail the run)"
        ]
    for check in report["checks"]:
        outcome = "pass" if check["passed"] else "; ".join(check["failures"]).replace("|", "\\|")
        if not check["passed"] and not check.get("blocking", True):
            outcome = f"⚠️ warning (non-blocking): {outcome}"
        lines.append(
            f"| {check['name']} | `{check['url_path']}` | {check['status']} | "
            f"{check['latency_ms']} | {check['attempts']} | {outcome} |"
        )
    return "\n".join(lines) + "\n"


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--base-url", required=True)
    parser.add_argument("--profile", required=True)
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    parser.add_argument("--attempts", type=int, default=3, help="tries per request on network/5xx errors")
    parser.add_argument("--retry-delay", type=float, default=5.0, help="seconds, grows linearly")
    parser.add_argument("--timeout", type=float, default=20.0, help="seconds per request")
    parser.add_argument(
        "--expected-revision",
        default=os.environ.get("SMOKE_EXPECTED_REVISION", ""),
        help="fail unless /health reports this commit SHA (empty: no assertion)",
    )
    parser.add_argument(
        "--warn-revision",
        default=os.environ.get("SMOKE_WARN_REVISION", ""),
        help="warn (never fail) when /health does not report this commit SHA",
    )
    parser.add_argument(
        "--revision-polls",
        type=int,
        default=8,
        help="extra /health reads, before the checks, while the expected "
        "revision is not served yet (bounded wait: polls x interval)",
    )
    parser.add_argument("--revision-poll-interval", type=float, default=15.0, help="seconds between those reads")
    parser.add_argument("--output-json", type=Path)
    parser.add_argument("--output-markdown", type=Path)
    args = parser.parse_args(argv)

    try:
        profile = load_profile(args.config, args.profile)
        base_url = validate_base_url(args.base_url, profile["allowed_host_patterns"])
    except SmokeConfigError as exc:
        print(f"deploy-smoke: {exc}", file=sys.stderr)
        return 2

    fetch = make_fetcher(args.timeout)
    attempts = max(1, args.attempts)
    results, served, observations = run_smoke(
        base_url,
        profile["checks"],
        fetch,
        args.expected_revision,
        args.revision_polls,
        args.revision_poll_interval,
        attempts,
        args.retry_delay,
    )
    report = build_report(
        base_url, args.profile, results, served, args.expected_revision, args.warn_revision, observations
    )
    markdown = render_markdown(report)
    if args.output_json:
        args.output_json.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    if args.output_markdown:
        args.output_markdown.write_text(markdown, encoding="utf-8")
    print(markdown)
    return 0 if report["verdict"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
