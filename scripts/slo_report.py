#!/usr/bin/env python3
"""Error-budget report for the readiness SLO (docs/SLO.md, gap review S18).

Reads the run history of the uptime probe workflow
(.github/workflows/uptime-probe.yml, every 10 minutes) through the GitHub
REST API and prints a markdown report for rolling 7- and 30-day windows:
availability, error budget, budget consumed and remaining, and burn rate.

Each completed probe run is one sample:

- good: conclusion ``success`` (GET /health/ready returned 200 within 3 tries)
- bad: conclusion ``failure`` or ``timed_out``
- ignored: ``cancelled``, ``skipped``, ``neutral``, ``stale``,
  ``action_required`` and runs still in progress

The target is read from the "Readiness availability" row of docs/SLO.md, so
the document stays the single source of truth.

Latency is not computed: the probe writes curl's time only to the job log and
step summary, not to run metadata, and downloading thousands of logs would
exceed the API rate limit. Readiness latency stays a per-call value (see
docs/SLO.md).

Read-only. Needs GITHUB_TOKEN (actions: read) and GITHUB_REPOSITORY.

Usage: python scripts/slo_report.py [--windows 7,30] [--slo-doc docs/SLO.md]
"""
from __future__ import annotations

import argparse
import http.client
import json
import math
import os
import re
import sys
import urllib.error
import urllib.request
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import urlencode

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SLO_DOC = REPO_ROOT / "docs" / "SLO.md"
DEFAULT_WORKFLOW = "uptime-probe.yml"
DEFAULT_BRANCH = "main"
DEFAULT_WINDOWS = (7, 30)
PROBE_INTERVAL_MINUTES = 10  # uptime-probe.yml cron "4-59/10 * * * *"
SLI_ROW = "Readiness availability"
API_URL = "https://api.github.com"
USER_AGENT = "qa-intelligence-hub-slo-report/1"
TIMEOUT_S = 20.0
PER_PAGE = 100
# The runs API returns at most 1000 runs per filtered search; one day of
# 10-minute probes is ~144 runs, so the history is fetched one day at a time.
MAX_PAGES_PER_DAY = 10
REPOSITORY_PATTERN = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")

GOOD_CONCLUSIONS = frozenset({"success"})
BAD_CONCLUSIONS = frozenset({"failure", "timed_out"})

EXIT_OK = 0
EXIT_API_ERROR = 1
EXIT_BAD_INPUT = 2


class SloInputError(ValueError):
    """Arguments, environment or SLO document that cannot be used."""


class GitHubApiError(RuntimeError):
    """A GitHub API call failed."""


# --------------------------------------------------------------------------
# Pure math
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class BudgetReport:
    window_days: int
    target_pct: float
    good: int
    bad: int
    ignored: int

    @property
    def total(self) -> int:
        return self.good + self.bad

    @property
    def budget_fraction(self) -> float:
        """Share of samples allowed to be bad (100% - target)."""
        return (100.0 - self.target_pct) / 100.0

    @property
    def availability_pct(self) -> float | None:
        return None if self.total == 0 else 100.0 * self.good / self.total

    @property
    def allowed_bad(self) -> float:
        """Bad samples the budget allows for the samples observed."""
        return self.budget_fraction * self.total

    @property
    def consumed_pct(self) -> float | None:
        """Share of the error budget used. Over 100 means overspent."""
        if self.total == 0:
            return None
        if self.budget_fraction == 0:
            return 0.0 if self.bad == 0 else math.inf
        return 100.0 * self.bad / self.allowed_bad

    @property
    def remaining_pct(self) -> float | None:
        consumed = self.consumed_pct
        return None if consumed is None else 100.0 - consumed

    @property
    def burn_rate(self) -> float | None:
        """Observed error rate divided by the allowed error rate.

        1.0 spends exactly the budget over the window; above 1.0 the budget
        runs out before the window ends.
        """
        if self.total == 0:
            return None
        if self.budget_fraction == 0:
            return 0.0 if self.bad == 0 else math.inf
        return (self.bad / self.total) / self.budget_fraction

    @property
    def budget_minutes(self) -> float:
        """Time the budget allows not ready over the full window."""
        return self.window_days * 24 * 60 * self.budget_fraction

    @property
    def est_bad_minutes(self) -> int:
        """Rough time not ready: each bad run stands for one probe interval."""
        return self.bad * PROBE_INTERVAL_MINUTES

    @property
    def expected_runs(self) -> int:
        return self.window_days * 24 * 60 // PROBE_INTERVAL_MINUTES

    @property
    def coverage_pct(self) -> float:
        """Counted runs as a share of the runs the schedule should produce."""
        return 100.0 * self.total / self.expected_runs if self.expected_runs else 0.0

    @property
    def status(self) -> str:
        consumed = self.consumed_pct
        if consumed is None:
            return "no data"
        # consumed > 100 is the same as availability below target.
        return "exhausted" if consumed > 100.0 else "within budget"


def classify(conclusion: str | None, status: str | None = "completed") -> str:
    """Return 'good', 'bad' or 'ignored' for one workflow run."""
    if status != "completed":
        return "ignored"
    if conclusion in GOOD_CONCLUSIONS:
        return "good"
    if conclusion in BAD_CONCLUSIONS:
        return "bad"
    return "ignored"


def compute_budget(runs: Iterable[dict], target_pct: float, window_days: int,
                   now: datetime) -> BudgetReport:
    """Count runs created in (now - window_days, now] and build the report.

    ``runs`` are GitHub workflow-run objects (``created_at``, ``status``,
    ``conclusion``). Pure: no I/O, ``now`` is passed in.
    """
    if not 0.0 < target_pct <= 100.0:
        raise SloInputError(f"target must be in (0, 100], got {target_pct}")
    if window_days <= 0:
        raise SloInputError(f"window must be positive, got {window_days}")
    start = now - timedelta(days=window_days)
    counts = {"good": 0, "bad": 0, "ignored": 0}
    for run in runs:
        created = parse_time(run.get("created_at"))
        if created is None or not start < created <= now:
            continue
        counts[classify(run.get("conclusion"), run.get("status"))] += 1
    return BudgetReport(window_days, target_pct, counts["good"], counts["bad"], counts["ignored"])


def parse_time(value: object) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def read_target(slo_doc_text: str, sli: str = SLI_ROW) -> float:
    """Target percentage from the objectives table row that starts with ``sli``."""
    for line in slo_doc_text.splitlines():
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if len(cells) >= 3 and cells[0] == sli:
            match = re.fullmatch(r"(\d+(?:\.\d+)?)\s*%", cells[2])
            if match:
                return float(match.group(1))
            raise SloInputError(f"target cell for {sli!r} is not a percentage: {cells[2]!r}")
    raise SloInputError(f"no objectives row for {sli!r} in the SLO document")


# --------------------------------------------------------------------------
# Markdown
# --------------------------------------------------------------------------

def _pct(value: float | None, digits: int = 2) -> str:
    if value is None:
        return "n/a"
    if math.isinf(value):
        return "inf"
    return f"{value:.{digits}f}%"


def _rate(value: float | None) -> str:
    if value is None:
        return "n/a"
    if math.isinf(value):
        return "inf"
    return f"{value:.2f}x"


def render_markdown(reports: list[BudgetReport], repository: str, workflow: str,
                    now: datetime) -> str:
    target = reports[0].target_pct if reports else 0.0
    lines = [
        "## SLO error-budget report: readiness availability",
        "",
        f"Source: `{workflow}` runs on `{repository}`, generated "
        f"{now.strftime('%Y-%m-%d %H:%M UTC')}. Target **{target:g}%** "
        "(docs/SLO.md). One completed run = one sample; cancelled and skipped runs are ignored.",
        "",
        "| Window | Availability | Good / bad runs | Ignored | Budget (bad runs allowed) | "
        "Consumed | Remaining | Burn rate | Est. time not ready | Coverage | Status |",
        "|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for r in reports:
        lines.append(
            f"| {r.window_days} d | {_pct(r.availability_pct, 3)} | {r.good} / {r.bad} | {r.ignored} | "
            f"{r.allowed_bad:.1f} of {r.total} ({r.budget_minutes:.0f} min) | {_pct(r.consumed_pct, 1)} | "
            f"{_pct(r.remaining_pct, 1)} | {_rate(r.burn_rate)} | ~{r.est_bad_minutes} min | "
            f"{r.coverage_pct:.0f}% of {r.expected_runs} | {r.status} |"
        )
    lines += [
        "",
        "Burn rate = observed error rate / allowed error rate (1.0x spends the budget exactly "
        "over the window). Est. time not ready = bad runs x 10-minute probe interval. "
        "Coverage below 100% means GitHub delayed or dropped scheduled runs.",
        "",
        "Latency is not computed: the probe records response time only in job logs.",
    ]
    return "\n".join(lines) + "\n"


# --------------------------------------------------------------------------
# GitHub API (read-only)
# --------------------------------------------------------------------------

# (url, headers) -> (status, body). Injected so tests need no network.
Getter = Callable[[str, dict[str, str]], tuple[int, bytes]]


def make_getter(timeout_s: float = TIMEOUT_S) -> Getter:
    def get(url: str, headers: dict[str, str]) -> tuple[int, bytes]:
        req = urllib.request.Request(url, headers=headers, method="GET")
        try:
            with urllib.request.urlopen(req, timeout=timeout_s) as response:
                return response.status, response.read()
        except urllib.error.HTTPError as exc:
            return exc.code, b""
        except (urllib.error.URLError, http.client.HTTPException, TimeoutError, OSError) as exc:
            raise GitHubApiError(f"network error: {type(exc).__name__}") from None

    return get


def fetch_runs(repository: str, token: str, workflow: str, branch: str, since: datetime,
               now: datetime, get: Getter, api_url: str = API_URL) -> list[dict]:
    """All runs of ``workflow`` on ``branch`` created from ``since`` to ``now``."""
    headers = {
        "Accept": "application/vnd.github+json",
        "Authorization": f"Bearer {token}",
        "User-Agent": USER_AGENT,
        "X-GitHub-Api-Version": "2022-11-28",
    }
    runs: list[dict] = []
    day = since.date()
    while day <= now.date():
        created = f"{day.isoformat()}T00:00:00Z..{day.isoformat()}T23:59:59Z"
        for page in range(1, MAX_PAGES_PER_DAY + 1):
            query = urlencode({"created": created, "per_page": PER_PAGE, "page": page})
            url = f"{api_url}/repos/{repository}/actions/workflows/{workflow}/runs?{query}"
            status, body = get(url, headers)
            if status != 200:
                raise GitHubApiError(f"GET workflow runs for {day} returned HTTP {status}")
            batch = json.loads(body.decode("utf-8")).get("workflow_runs") or []
            runs.extend(run for run in batch if run.get("head_branch") == branch)
            if len(batch) < PER_PAGE:
                break
        day += timedelta(days=1)
    return runs


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------

def parse_windows(value: str) -> list[int]:
    try:
        windows = sorted({int(part) for part in value.split(",") if part.strip()})
    except ValueError:
        raise SloInputError(f"--windows must be comma-separated whole days, got {value!r}") from None
    if not windows or windows[0] <= 0 or windows[-1] > 90:
        raise SloInputError("--windows must be between 1 and 90 days")
    return windows


def main(argv: list[str] | None = None, env: dict[str, str] | None = None,
         get: Getter | None = None, now: datetime | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--windows", default=",".join(map(str, DEFAULT_WINDOWS)))
    parser.add_argument("--slo-doc", type=Path, default=DEFAULT_SLO_DOC)
    parser.add_argument("--workflow", default=DEFAULT_WORKFLOW)
    parser.add_argument("--branch", default=DEFAULT_BRANCH)
    args = parser.parse_args(argv)
    env = os.environ if env is None else env
    now = now or datetime.now(UTC)
    try:
        windows = parse_windows(args.windows)
        repository = env.get("GITHUB_REPOSITORY", "")
        token = env.get("GITHUB_TOKEN", "")
        if not REPOSITORY_PATTERN.fullmatch(repository):
            raise SloInputError("GITHUB_REPOSITORY must be set as owner/name")
        if not token:
            raise SloInputError("GITHUB_TOKEN must be set")
        if not re.fullmatch(r"[A-Za-z0-9_.-]+\.ya?ml", args.workflow):
            raise SloInputError("--workflow must be a workflow file name")
        target = read_target(args.slo_doc.read_text(encoding="utf-8"))
    except (SloInputError, OSError) as exc:
        print(f"slo_report: {exc}", file=sys.stderr)
        return EXIT_BAD_INPUT
    try:
        runs = fetch_runs(repository, token, args.workflow, args.branch,
                          now - timedelta(days=windows[-1]), now, get or make_getter())
    except (GitHubApiError, ValueError) as exc:
        print(f"slo_report: {str(exc).replace(token, '***')}", file=sys.stderr)
        return EXIT_API_ERROR
    reports = [compute_budget(runs, target, days, now) for days in windows]
    print(render_markdown(reports, repository, args.workflow, now), end="")
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
