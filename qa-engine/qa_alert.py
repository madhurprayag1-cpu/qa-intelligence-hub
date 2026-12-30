"""Turn a scheduled or production check outcome into one GitHub issue per source.

A failing check opens one issue (label ``qa-alert`` plus a hidden marker
``<!-- qa-alert-source: <source> -->``). Later failures of the same source add
a comment instead of a duplicate issue. Instrumented production checks close
an issue only on fresh, explicitly measured, exact-revision success. Other
legacy sources retain their existing recovery behavior. Slack is an optional,
best-effort extra, sent once per incident when the issue opens and closes, never
for a repeated failure on an issue that is already open.

Usage (see ``docs/ALERTING.md``)::

    python qa-engine/qa_alert.py --source post-deploy-smoke --status failure \\
        --title "Post-deploy smoke failed" --summary-file smoke.md \\
        --run-url https://github.com/o/r/actions/runs/1 --revision abc123

Environment: ``GITHUB_TOKEN`` (required unless ``--dry-run``),
``GITHUB_REPOSITORY`` (owner/name), ``GITHUB_API_URL`` (default
https://api.github.com), ``SLACK_WEBHOOK_URL`` (optional).

Exit codes: 0 alert handled (or nothing to do), 1 GitHub API error,
2 bad input (arguments or environment).

Safety:
- The token and webhook URL are never printed; error text is redacted.
- Every request has a timeout. Slack errors are warnings only: Slack must
  never fail the alert job.
- Only the issue that carries this source's marker is touched.
"""

from __future__ import annotations

import argparse
import http.client
import json
import os
import re
import sys
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlencode, urlsplit

USER_AGENT = "qa-intelligence-hub-qa-alert/1"
DEFAULT_API_URL = "https://api.github.com"
TIMEOUT_S = 20.0
LABEL = "qa-alert"
LABEL_COLOR = "d73a4a"
LABEL_DESCRIPTION = "Automated QA alert"
TITLE_PREFIX = "[qa-alert] "
MAX_SUMMARY_CHARS = 60_000
MAX_PAGES = 50  # 5000 open qa-alert issues: a safety stop, not a real limit
MAX_ERROR_CHARS = 300
SOURCE_PATTERN = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
REPOSITORY_PATTERN = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
STATUSES = ("success", "failure", "cancelled", "skipped", "not_measured")
MEASUREMENT_STATUSES = ("", "pass", "fail", "not_measured")
MEASURED_SOURCES = frozenset(
    {"post-deploy-smoke", "post-deploy-smoke-release", "uptime-probe", "db-health", "nightly-llm-eval"}
)
SHA_PATTERN = re.compile(r"[0-9a-f]{40}")
DEFAULT_MAX_AGE_SECONDS = 3600

EXIT_OK = 0
EXIT_API_ERROR = 1
EXIT_BAD_INPUT = 2


class AlertInputError(ValueError):
    """Arguments or environment that cannot be used."""


class GitHubApiError(RuntimeError):
    """A GitHub API call failed; the alert could not be recorded."""


@dataclass
class HttpResponse:
    status: int
    body: bytes
    error: str | None = None

    def json(self) -> Any:
        return json.loads(self.body.decode("utf-8")) if self.body else None


# (method, url, headers, body) -> response. Injected so tests need no network.
Requester = Callable[[str, str, dict[str, str], bytes | None], HttpResponse]


def make_requester(timeout_s: float = TIMEOUT_S) -> Requester:
    def request(method: str, url: str, headers: dict[str, str], body: bytes | None) -> HttpResponse:
        req = urllib.request.Request(url, data=body, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=timeout_s) as response:
                return HttpResponse(response.status, response.read())
        except urllib.error.HTTPError as exc:  # non-2xx still has a body
            return HttpResponse(exc.code, exc.read() if exc.fp else b"")
        except (urllib.error.URLError, http.client.HTTPException, TimeoutError, OSError) as exc:
            # Network failure: status 0 with the reason; the caller decides.
            reason = getattr(exc, "reason", exc)
            return HttpResponse(0, b"", f"{type(exc).__name__}: {reason}")

    return request


def redact(text: str, secrets: list[str]) -> str:
    for secret in secrets:
        if secret:
            text = text.replace(secret, "***")
    return text


@dataclass
class AlertRequest:
    source: str
    status: str
    title: str
    summary: str = ""
    run_url: str = ""
    revision: str = ""
    measurement_status: str = ""
    expected_revision: str = ""
    measured_at: str = ""
    max_age_seconds: int = DEFAULT_MAX_AGE_SECONDS

    @property
    def marker(self) -> str:
        return f"<!-- qa-alert-source: {self.source} -->"

    @property
    def issue_title(self) -> str:
        return f"{TITLE_PREFIX}{self.title}"


def parse_timestamp(value: Any) -> datetime | None:
    """Parse a timezone-aware ISO timestamp; invalid evidence is not recovery."""
    if not isinstance(value, str):
        return None
    try:
        stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if stamp.tzinfo is None or stamp.utcoffset() is None:
            return None
        return stamp.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        return None


def requires_measurement(alert: AlertRequest) -> bool:
    # Fixed production monitors must not treat workflow success as evidence.
    # Any other workflow can opt in with one or more measurement arguments.
    return alert.source in MEASURED_SOURCES or bool(
        alert.measurement_status or alert.expected_revision or alert.measured_at
    )


def recovery_blocker(alert: AlertRequest, now: datetime | None = None) -> str | None:
    if not requires_measurement(alert):
        return None
    if alert.measurement_status != "pass":
        return "measurement is not explicitly PASS"
    if (
        not SHA_PATTERN.fullmatch(alert.revision)
        or not SHA_PATTERN.fullmatch(alert.expected_revision)
        or alert.revision != alert.expected_revision
    ):
        return "measured revision does not match expected full commit SHA"
    measured = parse_timestamp(alert.measured_at)
    now = now if now is not None else datetime.now(timezone.utc)
    if measured is None or not 0 <= (now - measured).total_seconds() <= alert.max_age_seconds:
        return "measurement time missing, stale or in the future"
    return None


def validate_source(source: str) -> str:
    if not SOURCE_PATTERN.fullmatch(source):
        raise AlertInputError(f"invalid --source {source!r}: must match {SOURCE_PATTERN.pattern}")
    return source


def validate_https_url(value: str, name: str) -> str:
    parts = urlsplit(value)
    if parts.scheme != "https" or not parts.netloc:
        raise AlertInputError(f"{name} must be an https URL")
    return value


def read_summary(path: Path | None) -> str:
    if path is None:
        return ""
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        raise AlertInputError(f"cannot read --summary-file {path}: {exc.strerror}") from exc
    if len(text) > MAX_SUMMARY_CHARS:
        text = text[:MAX_SUMMARY_CHARS] + f"\n\n_Summary truncated to {MAX_SUMMARY_CHARS} characters._"
    return text


def render_details(alert: AlertRequest, heading: str) -> str:
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    lines = [
        f"### {heading}",
        "",
        f"- Source: `{alert.source}`",
        f"- Status: **{alert.status}**",
        f"- Run: {alert.run_url or 'unknown'}",
        f"- Revision: `{alert.revision or 'unknown'}`",
        f"- Time (UTC): {now}",
    ]
    if alert.measurement_status:
        lines += [
            f"- Measurement: **{alert.measurement_status.upper()}**",
            f"- Expected revision: `{alert.expected_revision or 'unknown'}`",
            f"- Measured at: {alert.measured_at or 'unknown'}",
        ]
    if alert.summary:
        lines += ["", "<details><summary>Summary</summary>", "", alert.summary.rstrip(), "", "</details>"]
    return "\n".join(lines) + "\n"


def render_issue_body(alert: AlertRequest) -> str:
    return f"{alert.marker}\n\n{render_details(alert, 'QA alert opened')}"


class GitHubClient:
    def __init__(self, request: Requester, api_url: str, repository: str, token: str):
        self._request = request
        self._base = f"{api_url.rstrip('/')}/repos/{repository}"
        self._token = token

    def call(
        self, method: str, path: str, payload: dict[str, Any] | None = None, ok: tuple = (200, 201)
    ) -> HttpResponse:
        headers = {
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {self._token}",
            "User-Agent": USER_AGENT,
            "X-GitHub-Api-Version": "2022-11-28",
        }
        body = None
        if payload is not None:
            headers["Content-Type"] = "application/json"
            body = json.dumps(payload).encode("utf-8")
        response = self._request(method, f"{self._base}{path}", headers, body)
        if response.status not in ok:
            raise GitHubApiError(self._describe(method, path, response))
        return response

    def _describe(self, method: str, path: str, response: HttpResponse) -> str:
        if response.status == 0:
            detail = response.error or "network error"
        else:
            detail = response.body.decode("utf-8", errors="replace")[:MAX_ERROR_CHARS]
        return redact(f"GitHub API {method} {path.split('?')[0]} -> {response.status}: {detail}", [self._token])

    def ensure_label(self) -> None:
        payload = {"name": LABEL, "color": LABEL_COLOR, "description": LABEL_DESCRIPTION}
        response = self.call("POST", "/labels", payload, ok=(201, 422))
        if response.status == 422 and not _already_exists(response):
            raise GitHubApiError(self._describe("POST", "/labels", response))

    def find_open_issue(self, marker: str) -> dict[str, Any] | None:
        match: dict[str, Any] | None = None
        for page in range(1, MAX_PAGES + 1):
            query = urlencode({"state": "open", "labels": LABEL, "per_page": 100, "page": page})
            items = self.call("GET", f"/issues?{query}", ok=(200,)).json() or []
            if not items:
                return match
            for item in items:
                # Only the canonical first-line marker identifies ownership.
                # Free-form summaries may quote a different source's marker.
                lines = (item.get("body") or "").splitlines()
                if "pull_request" in item or not lines or lines[0] != marker:
                    continue
                if match is not None and match["number"] != item["number"]:
                    raise GitHubApiError("multiple open issues carry the same QA alert source marker")
                match = item
        # Exhaustion is not proof of absence or uniqueness; fail before writing.
        raise GitHubApiError("QA alert issue lookup reached its pagination safety limit")

    def create_issue(self, title: str, body: str) -> dict[str, Any]:
        return self.call("POST", "/issues", {"title": title, "body": body, "labels": [LABEL]}).json()

    def comment(self, number: int, body: str) -> None:
        self.call("POST", f"/issues/{number}/comments", {"body": body})

    def close(self, number: int) -> None:
        self.call("PATCH", f"/issues/{number}", {"state": "closed", "state_reason": "completed"}, ok=(200,))


def _already_exists(response: HttpResponse) -> bool:
    try:
        errors = (response.json() or {}).get("errors") or []
    except (ValueError, AttributeError):
        return False
    return any(isinstance(e, dict) and e.get("code") == "already_exists" for e in errors)


def notify_slack(request: Requester, webhook: str, text: str) -> None:
    """Best effort: logs a warning on any problem and never raises."""
    if not webhook:
        print("qa-alert: Slack not configured, skipped")
        return
    if urlsplit(webhook).scheme != "https":
        print("qa-alert: warning: SLACK_WEBHOOK_URL is not https, Slack skipped", file=sys.stderr)
        return
    headers = {"Content-Type": "application/json", "User-Agent": USER_AGENT}
    response = request("POST", webhook, headers, json.dumps({"text": text}).encode("utf-8"))
    if response.status != 200:
        detail = response.error or f"HTTP {response.status}"
        print(f"qa-alert: warning: Slack notification failed ({redact(detail, [webhook])})", file=sys.stderr)
        return
    print("qa-alert: Slack notified")


def slack_text(alert: AlertRequest, state: str, issue_url: str) -> str:
    return f"QA alert {state}: {alert.source} ({alert.status})\nRun: {alert.run_url or 'unknown'}\nIssue: {issue_url}"


def handle_failure(client: GitHubClient, alert: AlertRequest) -> dict[str, Any]:
    issue = client.find_open_issue(alert.marker)
    if issue is None:
        client.ensure_label()
        issue = client.create_issue(alert.issue_title, render_issue_body(alert))
        action = "created"
    else:
        client.comment(issue["number"], render_details(alert, "Failed again"))
        action = "commented"
    return {"action": action, "issue": issue["number"], "issue_url": issue.get("html_url", "")}


def handle_success(client: GitHubClient, alert: AlertRequest) -> dict[str, Any]:
    blocker = recovery_blocker(alert)
    if blocker:
        return {"action": "not_measured", "reason": blocker}
    issue = client.find_open_issue(alert.marker)
    if issue is None:
        return {"action": "none"}
    if requires_measurement(alert):
        # A delayed/out-of-order green run must not close a more recently
        # updated incident. GitHub lists updated_at on issues; missing or
        # unreadable incident time is a reason to leave it open.
        updated = parse_timestamp(issue.get("updated_at"))
        measured = parse_timestamp(alert.measured_at)
        if updated is None or measured is None or measured <= updated:
            return {"action": "not_measured", "reason": "measurement predates or cannot be ordered against incident"}
    client.comment(issue["number"], f"Recovered in {alert.run_url or 'unknown run'}")
    client.close(issue["number"])
    return {"action": "closed", "issue": issue["number"], "issue_url": issue.get("html_url", "")}


def plan(alert: AlertRequest, repository: str, slack_configured: bool) -> dict[str, Any]:
    """The intended actions, for --dry-run. Makes no network calls."""
    actions = {
        "failure": [
            "find open issue by marker",
            "if none: ensure label and create issue",
            "if open: add comment (no Slack message)",
            "notify Slack only if a new issue was created and Slack is configured",
        ],
        "success": [
            "find open issue by marker",
            "if open: comment 'Recovered' and close it",
            "notify Slack if an issue was closed and Slack is configured",
        ],
    }.get(alert.status, ["nothing to do"])
    blocker = recovery_blocker(alert) if alert.status == "success" else None
    if blocker:
        actions = [f"leave incident open: {blocker}"]
    return {
        "dry_run": True,
        "repository": repository or "unknown",
        "source": alert.source,
        "status": alert.status,
        "label": LABEL,
        "marker": alert.marker,
        "issue_title": alert.issue_title,
        "run_url": alert.run_url or "unknown",
        "revision": alert.revision or "unknown",
        "measurement_status": alert.measurement_status or "unspecified",
        "expected_revision": alert.expected_revision or "unknown",
        "measured_at": alert.measured_at or "unknown",
        "summary_chars": len(alert.summary),
        "slack_configured": slack_configured,
        "actions": actions,
    }


def run(alert: AlertRequest, env: dict[str, str], request: Requester, dry_run: bool = False) -> int:
    repository = env.get("GITHUB_REPOSITORY", "")
    webhook = env.get("SLACK_WEBHOOK_URL", "")
    if dry_run:
        print(json.dumps(plan(alert, repository, bool(webhook)), indent=2))
        return EXIT_OK
    if alert.status not in ("failure", "success"):
        print(f"qa-alert: status {alert.status}, nothing to do")
        return EXIT_OK

    if alert.status == "success" and (blocker := recovery_blocker(alert)):
        print(f"qa-alert: {alert.source} NOT_MEASURED; leaving incident open ({blocker})")
        return EXIT_OK

    token = env.get("GITHUB_TOKEN", "")
    if not token:
        raise AlertInputError("GITHUB_TOKEN is required (or use --dry-run)")
    if not REPOSITORY_PATTERN.fullmatch(repository):
        raise AlertInputError("GITHUB_REPOSITORY must be set as owner/name")
    api_url = validate_https_url(env.get("GITHUB_API_URL") or DEFAULT_API_URL, "GITHUB_API_URL")
    client = GitHubClient(request, api_url, repository, token)

    try:
        if alert.status == "failure":
            result = handle_failure(client, alert)
        else:
            result = handle_success(client, alert)
    except GitHubApiError as exc:
        print(f"qa-alert: error: {redact(str(exc), [token, webhook])}", file=sys.stderr)
        return EXIT_API_ERROR

    print(f"qa-alert: {alert.source} {alert.status}: {json.dumps(result)}")
    # One Slack message per incident: the open issue already told Slack.
    if result["action"] == "created":
        notify_slack(request, webhook, slack_text(alert, "failing", result["issue_url"]))
    elif result["action"] == "commented":
        print(f"qa-alert: Slack skipped: issue #{result['issue']} already open")
    elif result["action"] == "closed":
        notify_slack(request, webhook, slack_text(alert, "recovered", result["issue_url"]))
    return EXIT_OK


def main(argv: list[str] | None = None, request: Requester | None = None, env: dict[str, str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--source", required=True, help="alert source slug, e.g. post-deploy-smoke")
    parser.add_argument("--status", required=True, type=str.lower, choices=STATUSES)
    parser.add_argument("--title", required=True, help="human title; prefixed with [qa-alert]")
    parser.add_argument("--summary-file", type=Path, help="Markdown added to the issue/comment")
    parser.add_argument("--run-url", default="", help="https link to the run")
    parser.add_argument("--revision", default="", help="tested commit SHA")
    parser.add_argument("--measurement-status", default="", type=str.lower, choices=MEASUREMENT_STATUSES)
    parser.add_argument("--expected-revision", default="", help="independently established expected commit SHA")
    parser.add_argument("--measured-at", default="", help="ISO timestamp of the actual completed measurement")
    parser.add_argument("--max-age-seconds", type=int, default=DEFAULT_MAX_AGE_SECONDS)
    parser.add_argument("--dry-run", action="store_true", help="print intended actions as JSON, no network")
    args = parser.parse_args(argv)

    environment = dict(os.environ) if env is None else env
    try:
        validate_source(args.source)
        if args.run_url:
            validate_https_url(args.run_url, "--run-url")
        if not args.title.strip():
            raise AlertInputError("--title must not be empty")
        if args.max_age_seconds <= 0:
            raise AlertInputError("--max-age-seconds must be positive")
        alert = AlertRequest(
            source=args.source,
            status=args.status,
            title=args.title.strip(),
            summary=read_summary(args.summary_file),
            run_url=args.run_url,
            revision=args.revision,
            measurement_status=args.measurement_status,
            expected_revision=args.expected_revision,
            measured_at=args.measured_at,
            max_age_seconds=args.max_age_seconds,
        )
        return run(alert, environment, request or make_requester(), args.dry_run)
    except AlertInputError as exc:
        print(f"qa-alert: {exc}", file=sys.stderr)
        return EXIT_BAD_INPUT


if __name__ == "__main__":
    sys.exit(main())
