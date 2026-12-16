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

Same-IP rate limits (``--rate-limit-checks``, env ``SMOKE_RATE_LIMIT_CHECKS``;
the workflow sets it): after every other check and the revision check, each
``rate_limit_checks`` entry of the profile sends ``limit + 1`` requests from
this one client inside ONE fixed window of the API's limiter
(``backend/app/core/rate_limit.py``: window = calendar minute). The first
``limit`` must answer ``expect_status`` and the last must be 429 with a
``Retry-After`` of 1..window seconds. The burst starts ``RATE_LIMIT_START_OFFSET_S``
seconds after a window boundary (waiting for that clock boundary, not a fixed
test sleep). A window roll during the burst (runner clock or the servers'
``Date`` headers) or a 429 before the last request (the bucket already had
hits) is INCONCLUSIVE: the burst is repeated once in the next window, then
the check fails. It runs last, so a spent budget cannot break other checks.

The expected ``limit`` and ``window_seconds`` live only in the config entry,
which also names the API settings they must equal (``settings``, e.g.
``RATE_LIMIT_AI_PER_MINUTE``; the API reads them from RATE_LIMIT_* environment
variables and sends no limit header). If production overrides one, the entry
must be changed to match: a first 429 at another request than ``limit + 1``
then fails with a message that names the entry and the settings.

Feature gate: the profile's ``rate_limit_min_revision`` is the commit that
added the limiter. The checks run only when ``git merge-base --is-ancestor``
shows that the revision production serves (``GET /health``) contains it; a
build without it gets one non-blocking ``rate-limit-checks`` warning instead
(a notice, not a pass). When git cannot tell (served revision unknown, commit
missing from the checkout, shallow clone), the checks run: fail closed.

Exit codes: 0 every check passed, 1 a check failed, 2 bad input (config,
profile or a URL that is not allowed).

Safety:
- The regular checks are GET requests only, so they never change deployed
  state. A rate-limit check may POST, but only a body the API rejects with a
  4xx (``expect_status``) before the route handler runs; the burst stops at
  the first other status. The only thing a counted request writes is the
  limiter's own counter (a hashed client key and a count), which any request
  to a limited route writes.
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
import email.utils
import http.client
import json
import math
import os
import re
import subprocess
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
# Rate-limit checks: config keys, and how the burst is placed in a window.
KNOWN_RATE_LIMIT_KEYS = {"name", "method", "paths", "json_body", "limit", "window_seconds", "expect_status", "settings"}
RATE_LIMIT_METHODS = {"GET", "POST"}
# "settings" names the API setting (RATE_LIMIT_* env var of RateLimitSettings in
# backend/app/core/rate_limit.py) that each of these values must equal.
RATE_LIMIT_SETTING_KEYS = {"limit", "window_seconds"}
_SETTING_NAME = re.compile(r"RATE_LIMIT_[A-Z0-9_]+")
_FULL_SHA = re.compile(r"[0-9a-f]{40}")
RATE_LIMIT_GATE_NAME = "rate-limit-checks"
CONFIG_LABEL = ".qa/deploy-smoke.json"
REPO_ROOT = Path(__file__).resolve().parent.parent
# Start this many seconds after a window boundary and finish at least
# RATE_LIMIT_MARGIN_S before the next one, so a small clock difference between
# the runner and the API cannot move part of the burst into another window.
RATE_LIMIT_START_OFFSET_S = 2.0
RATE_LIMIT_MARGIN_S = 1.0
RATE_LIMIT_WINDOWS = 2  # first try + one retry in the next window after an INCONCLUSIVE one
# Allowed difference, in seconds, between the 429's Retry-After and the value a
# window_seconds fixed window gives on the runner clock (rate_limit.py:
# ceil(window_end - now)). The expected range already spans the server deciding
# anywhere between sending request limit+1 and receiving its answer, so this
# only covers clock skew between runner and API plus ceil rounding. FACT: in the
# six live bursts of runs 49848589234, 49850032799 and 49908811075 the observed
# Retry-After was 0 or +1 s off the receipt-time value (52/52, 50/49, 54/54,
# 52/52, 50/50, 52/52). 3 s leaves room for a skew several times that, and is far
# below the >= 30 s gap any shorter window that divides the minute produces.
RATE_LIMIT_RETRY_AFTER_TOLERANCE_S = 3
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
    # Informational evidence (rate-limit checks: what each burst observed).
    notes: List[str] = field(default_factory=list)


Fetcher = Callable[[str], HttpResult]
# (url, method, body) -> response; used only by the rate-limit checks.
Sender = Callable[[str, str, Optional[bytes]], HttpResult]


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D401
        return None


def make_fetcher(timeout_s: float) -> Fetcher:
    send = make_sender(timeout_s)

    def fetch(url: str) -> HttpResult:
        return send(url, "GET", None)

    return fetch


def make_sender(timeout_s: float) -> Sender:
    opener = urllib.request.build_opener(_NoRedirect())
    # identity encoding keeps Content-Length comparable with the bytes read.
    base_headers = {"User-Agent": USER_AGENT, "Accept": "*/*", "Accept-Encoding": "identity"}

    def send(url: str, method: str, payload: Optional[bytes]) -> HttpResult:
        headers = dict(base_headers)
        if payload is not None:
            headers["Content-Type"] = "application/json"
        request = urllib.request.Request(url, data=payload, headers=headers, method=method)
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

    return send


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
    rate_limit_checks = profiles[profile].get("rate_limit_checks") or []
    for check in rate_limit_checks:
        _validate_rate_limit_check(check)
    min_revision = profiles[profile].get("rate_limit_min_revision")
    if rate_limit_checks or min_revision is not None:
        # Required with rate-limit checks, so they can never run ungated.
        if not isinstance(min_revision, str) or not _FULL_SHA.fullmatch(min_revision):
            raise SmokeConfigError(
                f"profile {profile!r}: rate_limit_min_revision must be the full 40-character SHA "
                "of the commit that added the rate limiter"
            )
    return {
        "checks": checks,
        "allowed_host_patterns": patterns,
        "rate_limit_checks": rate_limit_checks,
        "rate_limit_min_revision": min_revision or "",
    }


def _validate_rate_limit_check(check: Dict[str, Any]) -> None:
    name = check.get("name")
    unknown = set(check) - KNOWN_RATE_LIMIT_KEYS
    if unknown:
        raise SmokeConfigError(f"rate-limit check {name!r} has unknown keys {sorted(unknown)}")
    paths = check.get("paths")
    if not name or not isinstance(paths, list) or not paths or not all(str(p).startswith("/") for p in paths):
        raise SmokeConfigError(f"rate-limit check {name!r} needs a name and paths starting with /")
    for key in ("limit", "window_seconds", "expect_status"):
        value = check.get(key)
        if isinstance(value, bool) or not isinstance(value, int) or value < 1:
            raise SmokeConfigError(f"rate-limit check {name!r}: {key} must be a positive integer")
    if check["expect_status"] == 429:
        raise SmokeConfigError(f"rate-limit check {name!r}: expect_status is the status below the limit, not 429")
    settings = check.get("settings")
    if (
        not isinstance(settings, dict)
        or set(settings) != RATE_LIMIT_SETTING_KEYS
        or not all(isinstance(v, str) and _SETTING_NAME.fullmatch(v) for v in settings.values())
    ):
        raise SmokeConfigError(
            f"rate-limit check {name!r}: settings must map limit and window_seconds to the API's "
            "RATE_LIMIT_* setting names"
        )
    method = check.get("method")
    if method not in RATE_LIMIT_METHODS:
        raise SmokeConfigError(f"rate-limit check {name!r}: method must be one of {sorted(RATE_LIMIT_METHODS)}")
    if method == "GET" and "json_body" in check:
        raise SmokeConfigError(f"rate-limit check {name!r}: a GET sends no json_body")
    if method == "POST":
        # Write-free by construction: a POST must send a body the API rejects
        # (4xx) before the route handler runs, so it can never create data.
        if "json_body" not in check:
            raise SmokeConfigError(f"rate-limit check {name!r}: a POST needs json_body")
        if not 400 <= check["expect_status"] < 500:
            raise SmokeConfigError(
                f"rate-limit check {name!r}: a POST must expect a 4xx rejection, got {check['expect_status']}"
            )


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


def _date_header_epoch(result: HttpResult) -> Optional[float]:
    """The response's ``Date`` header (server clock, 1 s resolution) as epoch seconds."""
    value = result.headers.get("date")
    if not value:
        return None
    try:
        return email.utils.parsedate_to_datetime(value).timestamp()
    except (TypeError, ValueError, IndexError):
        return None


def _retry_after(result: HttpResult) -> Optional[int]:
    value = result.headers.get("retry-after", "").strip()
    return int(value) if value.isdigit() else None


def _wait_for_window_start(window_s: int, clock: Callable[[], float], sleep: Callable[[float], None]) -> float:
    """Sleep until RATE_LIMIT_START_OFFSET_S after the next window boundary; return that start.

    The API's fixed window starts at ``int(now // window) * window`` (epoch
    seconds), so waiting for that clock boundary is what places the burst in
    one window; it is not a fixed delay hiding a race.
    """
    now = clock()
    start = math.floor(now / window_s) * window_s + RATE_LIMIT_START_OFFSET_S
    if start < now:
        start += window_s
    sleep(start - now)
    return start


@dataclass
class _Burst:
    outcome: str  # "pass", "fail" or "inconclusive"
    reasons: List[str]
    last_status: int
    sent: int
    note: str
    early_429_at: Optional[int] = None  # request number of a 429 before limit + 1


def config_hint(check: Dict[str, Any]) -> str:
    """Where the expected limit comes from, and which API settings it must match."""
    settings = check["settings"]
    return (
        f"the expected values come from rate_limit_checks entry {check['name']!r} in {CONFIG_LABEL} "
        f"(limit {check['limit']} = {settings['limit']}, window_seconds {check['window_seconds']} = "
        f"{settings['window_seconds']}); if production overrides those settings, set the entry to the same values"
    )


def _rate_limit_burst(
    base_url: str, check: Dict[str, Any], send: Sender, clock: Callable[[], float], sleep: Callable[[float], None]
) -> _Burst:
    """One burst of ``limit + 1`` requests inside one window, classified.

    Window roll detection:
    * runner clock: the burst must run from RATE_LIMIT_MARGIN_S after the window
      start to RATE_LIMIT_MARGIN_S before its end;
    * API clock, when the last answer is the 429: its ``Retry-After`` is
      ``ceil(window_end - now)`` on the limiter's own clock, so at least
      ``window - Retry-After`` seconds of that window had passed. Every earlier
      request of the burst is in the same window only if that is at least the
      burst's duration. Request N itself is in the window the 429 counted.
    * without a 429 (nothing from the limiter's clock), the edge's ``Date``
      headers: two different minutes there = INCONCLUSIVE, not a fail. They are
      not used when the 429 is there: run 49848589234 (PR 254, job 153601296166) saw them span
      two minutes while the runner clock and Retry-After both put the burst
      inside one window.
    * window length: the 429's ``Retry-After`` must match ``ceil(window_end -
      now)`` for the configured window on the runner clock, within
      RATE_LIMIT_RETRY_AFTER_TOLERANCE_S; otherwise production uses another
      window (RATE_LIMIT_WINDOW_SECONDS), e.g. 30 s gives ~23-28 instead of ~53.
    """
    limit, window, expected = check["limit"], check["window_seconds"], check["expect_status"]
    payload = json.dumps(check["json_body"]).encode() if "json_body" in check else None
    _wait_for_window_start(window, clock, sleep)
    statuses: List[int] = []
    served_at: List[float] = []
    first_sent = clock()
    last_sent = last_done = first_sent
    last: Optional[HttpResult] = None
    for index in range(limit + 1):
        path = check["paths"][index % len(check["paths"])]
        last_sent = clock()
        last = send(urljoin(base_url, path), check["method"], payload)
        last_done = clock()
        statuses.append(last.status)
        date = _date_header_epoch(last)
        if date is not None:
            served_at.append(date)
        number = index + 1
        if last.status == 429 and number <= limit:
            break  # counted before this burst: retried in a fresh window
        if last.status not in (expected, 429):
            break  # stop at once: never keep sending after an unexpected answer
    assert last is not None  # limit >= 1 (validated)
    number = len(statuses)
    duration = last_done - first_sent
    window_id = math.floor(first_sent / window)
    runner_rolled = (
        math.floor((first_sent - RATE_LIMIT_MARGIN_S) / window) != window_id
        or math.floor((last_done + RATE_LIMIT_MARGIN_S) / window) != window_id
    )
    date_rolled = len({math.floor(t / window) for t in served_at}) > 1
    counts = ", ".join(f"{statuses.count(s)}x{s}" for s in dict.fromkeys(statuses))
    retry_after = _retry_after(last) if last.status == 429 else None
    # Retry-After this window gives for the 429, by the runner clock: the limiter
    # decided between sending the request (most seconds left) and receiving the
    # answer (fewest). Only used when the burst stayed in one runner window.
    window_end = (window_id + 1) * window
    # (rounded to the millisecond first, so float noise at epoch magnitude cannot add a second)
    expected_ra = (math.ceil(round(window_end - last_done, 3)), math.ceil(round(window_end - last_sent, 3)))
    dates = ""
    if served_at:
        first, latest = (time.strftime("%H:%M:%S", time.gmtime(t)) for t in (min(served_at), max(served_at)))
        dates = f"; Date headers {first}..{latest} UTC"
    note = (
        f"{number} {check['method']} in {round(duration, 1)} s from second "
        f"{round(first_sent % window, 1)} of the window: {counts}"
        + (
            f"; Retry-After {last.headers.get('retry-after')!r} (a {window} s window gives "
            f"{expected_ra[0]}..{expected_ra[1]})"
            if last.status == 429
            else ""
        )
        + dates
    )

    def result(outcome: str, *reasons: str) -> _Burst:
        return _Burst(outcome, list(reasons), last.status, number, note)

    if last.status == 0 or last.status >= 500:
        detail = last.error or f"status {last.status}"
        return result("inconclusive", f"request {number} failed ({detail}): unknown whether it was counted")
    if last.status not in (expected, 429):
        return result(
            "fail", f"request {number} returned {last.status}, expected {expected} (or 429 as request {limit + 1})"
        )
    if runner_rolled:
        return result("inconclusive", "the burst crossed a window boundary on the runner clock")
    if number <= limit:
        burst = result(
            "inconclusive", f"429 at request {number} of {limit + 1}: the bucket already had hits this window"
        )
        burst.early_429_at = number
        return burst
    if last.status != 429:
        if date_rolled:
            return result("inconclusive", "the server Date headers span two windows")
        return result(
            "fail",
            f"request {number} returned {last.status}, expected 429: the {limit}/window limit was not enforced",
            f"either the limiter is off or production allows more than {limit} per {window} s; {config_hint(check)}",
        )
    if retry_after is None or not 1 <= retry_after <= window:
        reasons = [f"429 without a valid Retry-After (got {last.headers.get('retry-after')!r}, need 1..{window})"]
        if retry_after is not None and retry_after > window:
            reasons.append(f"a Retry-After above {window} s means a longer window in production; {config_hint(check)}")
        return result("fail", *reasons)
    if window - retry_after < duration:
        return result(
            "inconclusive",
            f"Retry-After {retry_after} puts the limiter at >= {window - retry_after} s into its window, "
            f"less than the {round(duration, 1)} s burst: the first requests may be in the previous window",
        )
    low, high = expected_ra[0] - RATE_LIMIT_RETRY_AFTER_TOLERANCE_S, expected_ra[1] + RATE_LIMIT_RETRY_AFTER_TOLERANCE_S
    if not low <= retry_after <= high:
        return result(
            "fail",
            f"window mismatch: the 429 came at second {round(last_done - window_id * window, 1)} of a {window} s "
            f"window on the runner clock, so Retry-After should be {expected_ra[0]}..{expected_ra[1]} "
            f"(+/- {RATE_LIMIT_RETRY_AFTER_TOLERANCE_S} s for clock skew), got {retry_after}: production does not "
            f"use a {window} s window",
            config_hint(check),
        )
    return result("pass")


def run_rate_limit_check(
    base_url: str,
    check: Dict[str, Any],
    send: Sender,
    clock: Callable[[], float] = time.time,
    sleep: Callable[[float], None] = time.sleep,
) -> CheckResult:
    """Prove one client gets ``limit`` requests per window and a 429 for the next one.

    An INCONCLUSIVE burst is repeated once in the next window, then it fails.
    """
    notes: List[str] = []
    bursts: List[_Burst] = []
    started = clock()
    for window_number in range(1, RATE_LIMIT_WINDOWS + 1):
        burst = _rate_limit_burst(base_url, check, send, clock, sleep)
        bursts.append(burst)
        reasons = f" ({'; '.join(burst.reasons)})" if burst.reasons else ""
        notes.append(f"window {window_number}: {burst.outcome.upper()}: {burst.note}{reasons}")
        if burst.outcome != "inconclusive":
            break
    burst = bursts[-1]
    failures = list(burst.reasons)
    if burst.outcome == "inconclusive":
        early = {b.early_429_at for b in bursts}
        if len(bursts) > 1 and len(early) == 1 and None not in early:
            # The same early position in two fresh windows is not leftover
            # hits: production enforces a lower limit than the config expects.
            first = early.pop()
            assert first is not None
            failures = [
                f"limit mismatch: the first 429 came at request {first} in {len(bursts)} fresh windows, expected "
                f"at request {check['limit'] + 1}: production allows {first - 1} per {check['window_seconds']} s, "
                f"not {check['limit']}",
                config_hint(check),
            ]
        else:
            failures.insert(0, f"INCONCLUSIVE in {RATE_LIMIT_WINDOWS} windows")
            if any(b.early_429_at is not None for b in bursts):
                failures.append(f"if production enforces a lower limit, {config_hint(check)}")
    return CheckResult(
        check["name"],
        ",".join(check["paths"]),
        burst.outcome == "pass",
        burst.last_status,
        round((clock() - started) * 1000, 1),
        window_number,
        failures,
        notes=notes,
    )


def run_rate_limit_checks(
    base_url: str,
    checks: List[Dict[str, Any]],
    send: Sender,
    clock: Optional[Callable[[], float]] = None,
    sleep: Optional[Callable[[float], None]] = None,
) -> List[CheckResult]:
    # Resolved per call so tests can patch time.time / time.sleep.
    clock = clock or time.time
    sleep = sleep or time.sleep
    return [run_rate_limit_check(base_url, check, send, clock, sleep) for check in checks]


def git_includes(ancestor: str, descendant: str, repo: Path = REPO_ROOT) -> Optional[bool]:
    """Whether commit ``descendant`` contains ``ancestor`` (``git merge-base --is-ancestor``).

    None when git cannot tell: git missing, a shallow clone (history cut off,
    so "not an ancestor" could be false), or a commit not in the checkout.
    """
    if not (_REVISION_PATTERN.fullmatch(ancestor) and _REVISION_PATTERN.fullmatch(descendant)):
        return None

    def git(*args: str) -> "subprocess.CompletedProcess[str]":
        return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, timeout=30, check=False)

    try:
        shallow = git("rev-parse", "--is-shallow-repository")
        if shallow.returncode != 0 or shallow.stdout.strip() != "false":
            return None
        answer = git("merge-base", "--is-ancestor", ancestor, descendant)
    except (OSError, subprocess.SubprocessError):
        return None
    return {0: True, 1: False}.get(answer.returncode)


def rate_limit_gate(
    served: str, min_revision: str, includes: Callable[[str, str], Optional[bool]] = git_includes
) -> tuple[bool, str]:
    """(run the rate-limit checks?, note): only on a served build that contains ``min_revision``.

    Fail closed: when it cannot be decided, the checks run (a build without the
    limiter then fails them loudly); they are skipped only on a proven older build.
    """
    if not min_revision:
        return True, ""
    short = min_revision[:7]
    if not _REVISION_PATTERN.fullmatch(served):
        return True, f"served revision unknown, so not known to lack the limiter ({short}): checks run (fail closed)"
    answer = includes(min_revision, served)
    if answer is None:
        return True, (
            f"git could not tell whether served revision {served[:12]} contains the limiter ({short}): "
            "checks run (fail closed)"
        )
    if answer:
        return True, f"served revision {served[:12]} contains the limiter ({short})"
    return False, (
        f"SKIPPED: production serves {served[:12]}, which does not contain the rate limiter "
        f"({short}, rate_limit_min_revision in {CONFIG_LABEL}); the checks run once a build that contains it is served"
    )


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
        if check.get("notes"):
            outcome += " · " + "; ".join(check["notes"]).replace("|", "\\|")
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
    parser.add_argument(
        "--rate-limit-checks",
        action="store_true",
        default=os.environ.get("SMOKE_RATE_LIMIT_CHECKS", "").strip().lower() in {"1", "true", "yes"},
        help="also run the profile's same-IP rate-limit checks, last (each takes up to two minutes)",
    )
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
    if args.rate_limit_checks and profile["rate_limit_checks"]:
        # Only against a build that contains the limiter (fail closed when unknown).
        run_them, gate_note = rate_limit_gate(served, profile["rate_limit_min_revision"], git_includes)
        if run_them:
            # Last: a spent budget must not break the checks above.
            limited = run_rate_limit_checks(base_url, profile["rate_limit_checks"], make_sender(args.timeout))
            for result in limited:
                if gate_note:
                    result.notes.insert(0, gate_note)
            results.extend(limited)
        else:
            # A visible, non-blocking warning, never a pass.
            names = ",".join(c["name"] for c in profile["rate_limit_checks"])
            results.append(CheckResult(RATE_LIMIT_GATE_NAME, names, False, 0, 0.0, 0, [gate_note], blocking=False))
            if os.environ.get("GITHUB_ACTIONS") == "true":
                print(f"::notice title=Rate-limit checks skipped::{gate_note}")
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
