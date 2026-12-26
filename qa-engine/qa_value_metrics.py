"""QA value metrics: turn the evidence CI already produces into business numbers.

Two steps, so the arithmetic is testable without network access:

    # 1. Fetch: GitHub PR/deploy/run history + the latest CI evidence artifacts
    python qa-engine/qa_value_metrics.py fetch --repo owner/name --window-days 30 \\
        --out "$RUNNER_TEMP/qa-value"

    # 2. Build: compute the metrics JSON the "QA Value" dashboard renders
    python qa-engine/qa_value_metrics.py build --input "$RUNNER_TEMP/qa-value" \\
        --quarantine .qa/quarantine.json --output-json qa-value-metrics.json \\
        --output-markdown qa-value-metrics.md

Every number comes from a named source (a CI artifact or the GitHub API). A
metric without data is reported as "N/A" with the reason; nothing is estimated
or filled in. Definitions are in docs/QA_VALUE_METRICS.md.
"""

from __future__ import annotations

import argparse
import json
import re
import statistics
import subprocess  # nosec B404 - fixed gh argv, no shell
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from regression_lane import junit_failures, miss_report  # noqa: E402

SCHEMA_VERSION = 1
DEFAULT_WINDOW_DAYS = 30
HISTORY_FILE = "github-history.json"
ARTIFACTS_DIR = "artifacts"
MAX_TRIAGE_RUNS = 50
MAX_LANE_RUNS = 30
MAX_TIMED_RUNS = 20
MUTATION_ARTIFACT = "mutation-testing-evidence"
SMOKE_ARTIFACT = "post-deploy-smoke-evidence"
# Runs that check the production domain. Pull-request runs test the smoke checks
# themselves, and a manual run can target any URL, so neither counts.
SMOKE_EVENTS = ("deployment_status", "schedule", "repository_dispatch")
# deploy_smoke.py adds this check when production serves another revision than
# the expected one: a finished build is not live until it is promoted.
REVISION_CHECK = "deployed-revision"
# A weekly rate from less than one observed week would be an extrapolation.
MIN_OBSERVED_DAYS = 7
FAST_LANE_JOB = "regression-fast-lane"
FULL_SUITE_JOB = "backend"
# Artifact name -> how many of the newest unexpired copies to fetch.
LATEST_ONLY = {
    "flaky-test-report": 1,
    "requirement-traceability": 1,
    "api-fuzz": 1,
    "failure-triage": MAX_TRIAGE_RUNS,
}

Json = Dict[str, Any]


# --------------------------------------------------------------------------- #
# Small helpers
# --------------------------------------------------------------------------- #
def parse_ts(value: Optional[str]) -> Optional[datetime]:
    if not value:
        return None
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def in_window(value: Optional[str], since: datetime) -> bool:
    ts = parse_ts(value)
    return ts is not None and ts >= since


def _num(value: float) -> str:
    return f"{value:.1f}".rstrip("0").rstrip(".") if isinstance(value, float) else str(value)


def metric(
    mid: str, label: str, value: Optional[float], unit: str, source: str, detail: str, display: Optional[str] = None
) -> Json:
    """One dashboard metric. value None means no data: shown as N/A with detail as the reason."""
    if value is None:
        return {
            "id": mid,
            "label": label,
            "value": None,
            "unit": unit,
            "display": "N/A",
            "status": "na",
            "source": source,
            "detail": detail,
        }
    suffix = {"percent": "%", "hours": " h", "minutes": " min", "ratio": "x", "per_week": "/week"}
    shown = display or f"{_num(value)}{suffix.get(unit, '')}"
    return {
        "id": mid,
        "label": label,
        "value": value,
        "unit": unit,
        "display": shown,
        "status": "ok",
        "source": source,
        "detail": detail,
    }


def section(sid: str, title: str, description: str, metrics: List[Json]) -> Json:
    return {"id": sid, "title": title, "description": description, "metrics": metrics}


def _read_json(path: Path) -> Optional[Json]:
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        print(f"warning: ignoring unreadable {path}: {exc}", file=sys.stderr)
        return None
    return data if isinstance(data, dict) else None


def _artifact_runs(root: Path, name: str) -> List[Path]:
    """Run directories of one artifact, newest run first (run ids grow over time)."""
    base = root / ARTIFACTS_DIR / name
    if not base.is_dir():
        return []
    runs = [p for p in base.iterdir() if p.is_dir() and p.name.isdigit()]
    return sorted(runs, key=lambda p: int(p.name), reverse=True)


def _find(run_dir: Path, file_name: str) -> Optional[Path]:
    hits = sorted(run_dir.rglob(file_name))
    return hits[0] if hits else None


def _no_data(history: Json, name: str, reason: str) -> str:
    """Why an artifact gives no number: a failed download is not the same as no artifact."""
    failed = (history.get("failed_downloads") or {}).get(name)
    return f"Not measured: could not download the {name} artifact of {len(failed)} run(s)." if failed else reason


def _run_label(run_dir: Path, name: str) -> str:
    return f"{name} artifact, workflow run {run_dir.name}"


# --------------------------------------------------------------------------- #
# Sections (pure: parsed inputs in, metrics out)
# --------------------------------------------------------------------------- #
def reliability_section(root: Path, history: Json, quarantine: Optional[Json]) -> Json:
    runs = _artifact_runs(root, "flaky-test-report")
    report = _read_json(_find(runs[0], "flaky-report.json")) if runs and _find(runs[0], "flaky-report.json") else None
    hist = _read_json(_find(runs[0], "history.json")) if runs and _find(runs[0], "history.json") else None
    src = _run_label(runs[0], "flaky-test-report") if runs else "flaky-test-report artifact"
    none = _no_data(history, "flaky-test-report", "No flaky-test report artifact found in the window.")
    flaky = len(report["flaky_tests"]) if report else None
    observed = len({t for r in (hist or {}).get("runs", []) for t in r.get("results", {})}) if hist else 0
    rate = round(100 * flaky / observed, 2) if report and observed else None
    q_entries = (quarantine or {}).get("entries")
    main_runs = [
        r
        for r in history.get("ci_runs", [])
        if r.get("event") == "push" and r.get("conclusion") in ("success", "failure")
    ]
    passed = sum(r["conclusion"] == "success" for r in main_runs)
    return section(
        "reliability",
        "Test reliability",
        "Flaky tests waste engineer time and hide real bugs.",
        [
            metric(
                "flaky_tests",
                "Flaky tests detected",
                flaky,
                "count",
                src,
                f"Tests that both passed and failed on the same revision over the last "
                f"{report['runs_analyzed']} CI run(s)."
                if report
                else none,
            ),
            metric(
                "flaky_rate",
                "Flaky test rate",
                rate,
                "percent",
                src,
                f"{flaky} of {observed} tests seen in the flaky-test history."
                if rate is not None
                else "Needs the flaky-test history with at least one recorded run.",
            ),
            metric(
                "quarantined_tests",
                "Tests in quarantine",
                len(q_entries) if isinstance(q_entries, list) else None,
                "count",
                ".qa/quarantine.json",
                "Active quarantine entries in the repository."
                if isinstance(q_entries, list)
                else "Quarantine file missing or invalid.",
            ),
            metric(
                "main_pass_rate",
                "Main branch CI pass rate",
                round(100 * passed / len(main_runs), 1) if main_runs else None,
                "percent",
                "GitHub Actions API (CI runs on main)",
                f"{passed} of {len(main_runs)} completed CI runs on main passed."
                if main_runs
                else "No completed CI runs on main in the window.",
            ),
        ],
    )


def triage_section(root: Path, history: Json) -> Json:
    reports = [
        (d, _read_json(p))
        for d in _artifact_runs(root, "failure-triage")[:MAX_TRIAGE_RUNS]
        if (p := _find(d, "failure-triage.json"))
    ]
    reports = [(d, r) for d, r in reports if r]
    failed = sum(int(r.get("failed_tests", 0)) for _, r in reports)
    clusters = sum(len(r.get("clusters", [])) for _, r in reports)
    src = f"failure-triage artifacts from {len(reports)} CI run(s)"
    if not reports:
        na = _no_data(history, "failure-triage", "No failure-triage artifact found in the window.")
        return section(
            "triage",
            "Failure triage",
            "Grouping failures by root signature cuts triage work.",
            [
                metric("failed_tests_triaged", "Failed tests triaged", None, "count", src, na),
                metric("failure_clusters", "Failure clusters", None, "count", src, na),
                metric("triage_reduction", "Triage items saved", None, "percent", src, na),
            ],
        )
    reduction = round(100 * (1 - clusters / failed), 1) if failed else None
    return section(
        "triage",
        "Failure triage",
        "Grouping failures by root signature cuts triage work.",
        [
            metric(
                "failed_tests_triaged",
                "Failed tests triaged",
                failed,
                "count",
                src,
                "Failed tests across the newest CI runs that uploaded a triage report.",
            ),
            metric(
                "failure_clusters",
                "Failure clusters",
                clusters,
                "count",
                src,
                "Distinct failure signatures an engineer has to look at.",
            ),
            metric(
                "triage_reduction",
                "Triage items saved",
                reduction,
                "percent",
                src,
                f"{failed} failures collapsed into {clusters} clusters (1 - clusters / failures)."
                if failed
                else "No failed tests in these runs, so there was nothing to cluster.",
            ),
        ],
    )


def _job_minutes(job: Json) -> Optional[float]:
    start, end = parse_ts(job.get("started_at")), parse_ts(job.get("completed_at"))
    if not start or not end or job.get("conclusion") != "success":
        return None
    return (end - start).total_seconds() / 60


def speed_section(root: Path, history: Json) -> Json:
    saved: List[float] = []
    for run in history.get("timed_runs", []):
        jobs = {j.get("name"): _job_minutes(j) for j in run.get("jobs", [])}
        full, fast = jobs.get(FULL_SUITE_JOB), jobs.get(FAST_LANE_JOB)
        if full is not None and fast is not None:
            saved.append(full - fast)
    lane_src = "GitHub Actions API (job timings of pull-request CI runs)"
    misses = []
    for d in _artifact_runs(root, "regression-fast-lane")[:MAX_LANE_RUNS]:
        plan_path = _find(d, "plan.json")
        junit = (
            _find(root / ARTIFACTS_DIR / "ci-evidence-backend" / d.name, "pytest-report.xml")
            if (root / ARTIFACTS_DIR / "ci-evidence-backend" / d.name).is_dir()
            else None
        )
        plan = _read_json(plan_path) if plan_path else None
        if plan and junit:
            misses.append(miss_report(plan, junit_failures(junit)))
    failures = sum(m["full_suite_failures"] for m in misses)
    missed = sum(m["missed_failures"] for m in misses)
    cascades = sum(m.get("cascade_failures", 0) for m in misses)
    miss_src = f"regression-fast-lane + ci-evidence-backend artifacts from {len(misses)} CI run(s)"
    return section(
        "speed",
        "Feedback speed",
        "Running only affected tests gives earlier feedback.",
        [
            metric(
                "fast_lane_minutes_saved",
                "Fast lane: minutes saved per PR run",
                round(statistics.median(saved), 1) if saved else None,
                "minutes",
                lane_src,
                f"Median of (full backend suite - fast lane) job time over {len(saved)} PR run(s)."
                if saved
                else "No PR CI run in the window with both jobs successful.",
            ),
            metric(
                "fast_lane_miss_rate",
                "Fast lane miss rate",
                round(100 * missed / failures, 1) if failures else None,
                "percent",
                miss_src,
                f"{missed} of {failures} full-suite failures were outside the fast-lane selection"
                + (f" ({cascades} more were cascades of a failure the lane caught)." if cascades else ".")
                if failures
                else (
                    "The full suite had no failures in these runs, so misses cannot be measured."
                    if misses
                    else _no_data(
                        history, "regression-fast-lane", "No fast-lane plan with matching JUnit results found."
                    )
                ),
            ),
        ],
    )


def coverage_section(root: Path, history: Json) -> Json:
    runs = _artifact_runs(root, "requirement-traceability")
    path = _find(runs[0], "traceability.json") if runs else None
    report = _read_json(path) if path else None
    src = _run_label(runs[0], "requirement-traceability") if runs else "requirement-traceability artifact"
    if not report:
        na = _no_data(history, "requirement-traceability", "No requirement-traceability artifact found in the window.")
        return section(
            "coverage",
            "Requirement coverage",
            "Proves every requirement is tested.",
            [
                metric("requirements_total", "Requirements tracked", None, "count", src, na),
                metric("requirements_covered", "Requirements covered by passing tests", None, "percent", src, na),
                metric("high_risk_gaps", "High-risk requirements without passing tests", None, "count", src, na),
            ],
        )
    reqs = report.get("requirements", [])
    covered = sum(r.get("status") == "COVERED" for r in reqs)
    return section(
        "coverage",
        "Requirement coverage",
        "Proves every requirement is tested.",
        [
            metric(
                "requirements_total",
                "Requirements tracked",
                len(reqs),
                "count",
                src,
                "Requirements in requirements/registry.json.",
            ),
            metric(
                "requirements_covered",
                "Requirements covered by passing tests",
                round(100 * covered / len(reqs), 1) if reqs else None,
                "percent",
                src,
                f"{covered} of {len(reqs)} requirements have executed, passing tests."
                if reqs
                else "The registry has no requirements.",
            ),
            metric(
                "high_risk_gaps",
                "High-risk requirements without passing tests",
                len(report.get("gaps", [])),
                "count",
                src,
                "Blocking risk levels: " + ", ".join(report.get("block_risks", [])) + ".",
            ),
        ],
    )


def _mutation_score(stats: Json) -> Optional[float]:
    explicit = stats.get("mutation_score")
    if type(explicit) in (int, float) and 0 <= explicit <= 100:
        return float(explicit)
    killed, survived = stats.get("killed"), stats.get("survived")
    if type(killed) is int and type(survived) is int and min(killed, survived) >= 0 and killed + survived:
        return round(100 * killed / (killed + survived), 1)
    return None


def _mutation_report_score(root: Path) -> Optional[float]:
    """Return a complete full-scope measurement; a measured zero is valid."""
    path = _find(root, "mutation-report.json")
    report = _read_json(path) if path else None
    if report is not None:
        if report.get("scope") != "full" or report.get("errors") != []:
            return None
        ratio = report.get("score")
        if type(ratio) in (int, float) and 0 <= ratio <= 1:
            return round(100 * ratio, 1)
        return None

    # Legacy score files have no scope. Require independent full-scope evidence.
    scope_path = _find(root, "mutation-scope.json")
    scope = _read_json(scope_path) if scope_path else None
    if not scope or scope.get("scope") != "full":
        return None
    for name in ("mutation-score.json", "mutmut-cicd-stats.json"):
        path = _find(root, name)
        stats = _read_json(path) if path else None
        if stats is not None and (score := _mutation_score(stats)) is not None:
            return score
    return None


def _latest_mutation_score(root: Path, history: Json) -> tuple[Optional[float], str]:
    """Read only the eligible runs selected for this fetch; do not use stale local folders."""
    for run in history.get("mutation_runs", []):
        path = root / ARTIFACTS_DIR / MUTATION_ARTIFACT / str(run["id"])
        score = _mutation_report_score(path)
        if score is not None:
            source = _run_label(path, MUTATION_ARTIFACT)
            if run.get("head_sha"):
                source += f" (main @ {run['head_sha'][:7]})"
            return score, source
    return None, f"{MUTATION_ARTIFACT} artifact"


def robustness_section(root: Path, history: Json) -> Json:
    fuzz_runs = _artifact_runs(root, "api-fuzz")
    fuzz_path = _find(fuzz_runs[0], "summary.json") if fuzz_runs else None
    fuzz = _read_json(fuzz_path) if fuzz_path else None
    fsrc = _run_label(fuzz_runs[0], "api-fuzz") if fuzz_runs else "api-fuzz artifact"
    fna = _no_data(history, "api-fuzz", "No API fuzz summary found in the window.")
    cases = (fuzz or {}).get("test_cases", {})
    case_total = cases.get("generated") if isinstance(cases, dict) else None
    ops = (fuzz or {}).get("operations", {})
    ops_tested = ops.get("tested") if isinstance(ops, dict) else None
    score, msrc = _latest_mutation_score(root, history)
    return section(
        "robustness",
        "Test effectiveness",
        "Shows the tests catch real bugs, not just run.",
        [
            metric(
                "fuzz_cases",
                "API fuzz cases generated",
                case_total if isinstance(case_total, int) else None,
                "count",
                fsrc,
                "Schemathesis requests generated from the OpenAPI schema." if fuzz else fna,
            ),
            metric(
                "fuzz_operations",
                "API operations fuzzed",
                ops_tested if isinstance(ops_tested, int) else None,
                "count",
                fsrc,
                f"Of {ops.get('total', '?')} operations in the OpenAPI schema." if fuzz else fna,
            ),
            metric(
                "fuzz_new_findings",
                "New API fuzz findings",
                len(fuzz["new_findings"]) if fuzz else None,
                "count",
                fsrc,
                "Crashes or schema violations not yet triaged." if fuzz else fna,
            ),
            metric(
                "fuzz_known_findings",
                "Known API fuzz findings",
                len(fuzz["known_findings"]) if fuzz else None,
                "count",
                fsrc,
                "Findings with a documented root cause in .qa/api-fuzz-known-issues.json." if fuzz else fna,
            ),
            metric(
                "mutation_score",
                "Mutation score",
                score,
                "percent",
                msrc,
                "Detected mutants / scored mutants (legacy reports may use killed / (killed + survived))."
                if score is not None
                else _no_data(
                    history,
                    MUTATION_ARTIFACT,
                    "No complete measured main-branch mutation result found in the window.",
                ),
            ),
        ],
    )


def _failed_checks(report: Json) -> set:
    """Names of the failed blocking checks; empty when the report holds no usable list."""
    checks = report.get("checks")
    entries = [c for c in checks if isinstance(c, dict)] if isinstance(checks, list) else []
    return {str(c.get("name")) for c in entries if not c.get("passed") and c.get("blocking", True)}


def _merge_short_revisions(seen: List[Json]) -> None:
    """Replace a short SHA by the one full SHA it belongs to, so that one revision counts once."""
    full = {o["served"] for o in seen if o["served"] and len(o["served"]) == 40}
    for o in seen:
        if o["served"] and len(o["served"]) < 40:
            matches = [sha for sha in full if sha.startswith(o["served"])]
            if len(matches) == 1:
                o["served"] = matches[0]


def _smoke_observations(root: Path, history: Json) -> tuple[List[Json], List[Json]]:
    """What each production smoke run saw, oldest first, and the runs without a readable report."""
    seen, unreadable = [], []
    for run in history.get("smoke_runs", []):
        if run.get("event") not in SMOKE_EVENTS or run.get("conclusion") not in ("success", "failure"):
            continue
        path = _find(root / ARTIFACTS_DIR / SMOKE_ARTIFACT / str(run.get("id")), "deploy-smoke.json")
        report = _read_json(path) if path else None
        at = parse_ts((report or {}).get("generated_at") or run.get("created_at"))
        if at is None:
            continue
        if report is None:
            unreadable.append({"at": at, "failed": run["conclusion"] == "failure"})
            continue
        served = str(report.get("served_revision") or "")
        seen.append(
            {
                "at": at,
                "served": served if re.fullmatch(r"[0-9a-f]{7,40}", served) else None,
                "failed": report.get("verdict") != "PASS" and _failed_checks(report) != {REVISION_CHECK},
            }
        )
    _merge_short_revisions(seen)
    return sorted(seen, key=lambda o: o["at"]), unreadable


def _unread_note(unreadable: List[Json], start: datetime) -> str:
    """Names the passing runs that are left out, so that a gap in the evidence is visible."""
    count = sum(not o["failed"] and o["at"] >= start for o in unreadable)
    return f" {count} passing smoke run(s) had no readable report and are left out." if count else ""


def _live_deploys_metric(seen: List[Json], unreadable: List[Json], end: Optional[datetime], no_report: str) -> Json:
    """Deploys = revisions that production started to serve while the smoke runs were watching."""
    label, source = "Deploys per week (at least)", f"served revision in {SMOKE_ARTIFACT} artifacts"
    known = [o for o in seen if o["served"]]
    if not known:
        return metric("live_deploys", label, None, "per_week", source, no_report)
    start = known[0]["at"]
    days = ((end or known[-1]["at"]) - start).total_seconds() / 86400
    if days < MIN_OBSERVED_DAYS:
        reason = f"Not measured: smoke reports cover {days:.1f} days, and a weekly rate needs {MIN_OBSERVED_DAYS}."
        return metric("live_deploys", label, None, "per_week", source, reason)
    # The first revision seen was already live, so it is not a deploy of this period.
    deploys = len({o["served"] for o in known} - {known[0]["served"]})
    return metric(
        "live_deploys",
        label,
        round(deploys / (days / 7), 1),
        "per_week",
        source,
        f"{deploys} new revision(s) seen live in {len(known)} smoke runs over {days:.1f} days (since {start:%Y-%m-%d}). "
        "A revision replaced before the next smoke run is missed." + _unread_note(unreadable, start),
    )


def _change_failure_metric(seen: List[Json], unreadable: List[Json], no_report: str) -> Json:
    """Share of the revisions seen live that failed a smoke check while live."""
    mid, label = "live_change_failure_rate", "Change failure rate (smoke checks)"
    source = f"failed checks in {SMOKE_ARTIFACT} artifacts"
    live = {o["served"] for o in seen if o["served"]}
    if not live:
        return metric(mid, label, None, "percent", source, no_report)
    start = min(o["at"] for o in seen if o["served"])
    failed = {o["served"] for o in seen if o["served"] and o["failed"]}
    counts = f"{len(failed)} of {len(live)} revision(s) seen live failed a smoke check while live"
    # Evidence from before the first known revision cannot be tied to any counted one.
    unknown = sum(o["failed"] and not o["served"] and o["at"] >= start for o in seen)
    unknown += sum(o["failed"] and o["at"] >= start for o in unreadable)
    if unknown:
        reason = f"Not measured: {unknown} failed smoke run(s) do not say which revision was live. Known: {counts}."
        return metric(mid, label, None, "percent", source, reason)
    return metric(
        mid,
        label,
        round(100 * len(failed) / len(live), 1),
        "percent",
        source,
        f"{counts}. A run that failed only because a newer build was not promoted yet does not count."
        + _unread_note(unreadable, start),
    )


def delivery_section(root: Path, history: Json, window_days: int) -> Json:
    builds = [d for d in history.get("deployments", []) if d.get("environment") == "Production"]
    open_hours = [
        (parse_ts(p["merged_at"]) - parse_ts(p["created_at"])).total_seconds() / 3600
        for p in history.get("merged_prs", [])
        if p.get("merged_at") and p.get("created_at")
    ]
    seen, unreadable = _smoke_observations(root, history)
    no_report = _no_data(
        history,
        SMOKE_ARTIFACT,
        "Not measured: no smoke report in the window says which revision production served.",
    )
    return section(
        "delivery",
        "Delivery",
        "How fast changes merge, and how often and how safely they go live.",
        [
            metric(
                "production_builds",
                "Production builds per week",
                round(len(builds) / (window_days / 7), 1) if builds else None,
                "per_week",
                "GitHub Deployments API (environment Production)",
                f"{len(builds)} production builds in {window_days} days. A build goes live only when it is promoted, "
                "so this is not a deploy count."
                if builds
                else "No production builds recorded in the window.",
            ),
            _live_deploys_metric(seen, unreadable, parse_ts(history.get("fetched_at")), no_report),
            metric(
                "pr_open_to_merge",
                "PR open to merge (median)",
                round(statistics.median(open_hours), 1) if open_hours else None,
                "hours",
                "GitHub Pulls API",
                f"Median over {len(open_hours)} merged PR(s). It ends at the merge, not when the change goes live."
                if open_hours
                else "No merged PRs in the window.",
            ),
            _change_failure_metric(seen, unreadable, no_report),
            metric(
                "escaped_defects",
                "Escaped defects",
                None,
                "count",
                "none",
                "Not tracked yet: no defect tracker tags bugs found in production.",
            ),
        ],
    )


def build(root: Path, quarantine: Optional[Json], now: Optional[datetime] = None) -> Json:
    history = _read_json(root / HISTORY_FILE) or {}
    window = int(history.get("window_days", DEFAULT_WINDOW_DAYS))
    return {
        "schema_version": SCHEMA_VERSION,
        "generated_at": (now or datetime.now(timezone.utc)).replace(microsecond=0).isoformat(),
        "repository": history.get("repository"),
        "window_days": window,
        "source": history.get("source", {"ci_run_id": None, "ci_run_url": None, "revision": None}),
        "sections": [
            reliability_section(root, history, quarantine),
            triage_section(root, history),
            speed_section(root, history),
            coverage_section(root, history),
            robustness_section(root, history),
            delivery_section(root, history, window),
        ],
    }


def render_markdown(report: Json) -> str:
    lines = [
        "## QA value metrics",
        "",
        f"Window: last {report['window_days']} days. Generated {report['generated_at']}.",
        "",
        "| Area | Metric | Value | Source |",
        "|---|---|---|---|",
    ]
    for sec in report["sections"]:
        for m in sec["metrics"]:
            lines.append(f"| {sec['title']} | {m['label']} | {m['display']} | {m['source']} |")
    return "\n".join(lines) + "\n"


# --------------------------------------------------------------------------- #
# Fetch (GitHub API via the gh CLI)
# --------------------------------------------------------------------------- #
Runner = Callable[[Sequence[str]], str]


def gh(args: Sequence[str]) -> str:
    return subprocess.run(["gh", *args], check=True, capture_output=True, text=True).stdout  # nosec B603 B607


def gh_pages(
    run: Runner, path: str, key: Optional[str], since: datetime, ts_field: str, max_pages: int = 10
) -> List[Json]:
    """Newest-first list endpoint, paged with page=N until items fall out of the window."""
    items: List[Json] = []
    for page in range(1, max_pages + 1):
        sep = "&" if "?" in path else "?"
        data = json.loads(run(["api", f"{path}{sep}per_page=100&page={page}"]))
        batch = data[key] if key else data
        items += [i for i in batch if in_window(i.get(ts_field), since)]
        if len(batch) < 100 or not in_window(batch[-1].get(ts_field), since):
            break
    return items


def fetch_history(run: Runner, repo: str, window_days: int, now: datetime) -> Json:
    since = now - timedelta(days=window_days)
    base = f"repos/{repo}"
    prs = gh_pages(run, f"{base}/pulls?state=closed&base=main&sort=updated&direction=desc", None, since, "updated_at")
    runs = gh_pages(run, f"{base}/actions/workflows/ci.yml/runs?status=completed", "workflow_runs", since, "created_at")
    smoke = gh_pages(
        run,
        f"{base}/actions/workflows/post-deploy-smoke.yml/runs?status=completed",
        "workflow_runs",
        since,
        "created_at",
    )
    deploys = gh_pages(run, f"{base}/deployments?environment=Production", None, since, "created_at")
    timed = []
    for r in [r for r in runs if r.get("event") == "pull_request"][:MAX_TIMED_RUNS]:
        jobs = json.loads(run(["api", f"{base}/actions/runs/{r['id']}/jobs?per_page=100"]))["jobs"]
        timed.append(
            {
                "id": r["id"],
                "jobs": [{k: j.get(k) for k in ("name", "started_at", "completed_at", "conclusion")} for j in jobs],
            }
        )
    keep = ("id", "event", "conclusion", "created_at", "head_branch", "head_sha")
    return {
        "repository": repo,
        "window_days": window_days,
        "fetched_at": now.replace(microsecond=0).isoformat(),
        "merged_prs": [
            {"number": p["number"], "created_at": p["created_at"], "merged_at": p["merged_at"]}
            for p in prs
            if in_window(p.get("merged_at"), since)
        ],
        "ci_runs": [
            {k: r.get(k) for k in keep}
            for r in runs
            if r.get("head_branch") == "main" or r.get("event") == "pull_request"
        ],
        "smoke_runs": [{k: r.get(k) for k in keep} for r in smoke],
        "deployments": [
            {"environment": d.get("environment"), "sha": d.get("sha"), "created_at": d.get("created_at")}
            for d in deploys
        ],
        "timed_runs": timed,
    }


def select_artifacts(artifacts: List[Json], since: datetime, main_runs: Iterable[int]) -> Dict[str, List[int]]:
    """Run ids to download per artifact name. Main-only for the 'latest state' reports."""
    main = set(main_runs)
    chosen: Dict[str, List[int]] = {}
    lane_runs: List[int] = []
    for art in artifacts:  # newest first
        if art.get("expired") or not in_window(art.get("created_at"), since):
            continue
        name, run_id = art["name"], art["workflow_run"]["id"]
        limit = LATEST_ONLY.get(name)
        main_only = name in ("flaky-test-report", "requirement-traceability", "api-fuzz")
        if limit and len(chosen.get(name, [])) < limit and (not main_only or run_id in main):
            chosen.setdefault(name, []).append(run_id)
        if name == "regression-fast-lane" and len(lane_runs) < MAX_LANE_RUNS:
            lane_runs.append(run_id)
    backend_runs = {
        a["workflow_run"]["id"] for a in artifacts if a["name"] == "ci-evidence-backend" and not a.get("expired")
    }
    pairs = [r for r in lane_runs if r in backend_runs]
    if pairs:
        chosen["regression-fast-lane"] = pairs
        chosen["ci-evidence-backend"] = pairs
    return chosen


Failures = Dict[str, List[int]]


def _download_artifact(
    run: Runner, repo: str, out: Path, name: str, run_id: int, failures: Optional[Failures] = None
) -> bool:
    """Download one artifact; a failed download is recorded in ``failures`` by artifact name."""
    try:
        run(
            [
                "run",
                "download",
                str(run_id),
                "--repo",
                repo,
                "--name",
                name,
                "--dir",
                str(out / ARTIFACTS_DIR / name / str(run_id)),
            ]
        )
    except subprocess.CalledProcessError as exc:  # expired or deleted
        print(f"warning: could not download {name} from run {run_id}: {exc.stderr or exc}", file=sys.stderr)
        if failures is not None:
            failures.setdefault(name, []).append(run_id)
        return False
    return True


def _fetch_smoke(
    run: Runner, repo: str, out: Path, smoke_runs: List[Json], since: datetime, failures: Optional[Failures] = None
) -> List[int]:
    """Download the report of every production smoke run that still has one."""
    path = f"repos/{repo}/actions/artifacts?name={SMOKE_ARTIFACT}"
    wanted = {r["id"] for r in smoke_runs if r.get("event") in SMOKE_EVENTS}
    available = {
        a["workflow_run"]["id"]
        for a in gh_pages(run, path, "artifacts", since, "created_at")
        if a.get("name") == SMOKE_ARTIFACT and not a.get("expired")
    }
    run_ids = sorted(wanted & available, reverse=True)
    return [i for i in run_ids if _download_artifact(run, repo, out, SMOKE_ARTIFACT, i, failures)]


def _fetch_mutation(
    run: Runner, repo: str, out: Path, artifacts: List[Json], since: datetime, failures: Optional[Failures] = None
) -> List[Json]:
    runs = gh_pages(
        run,
        f"repos/{repo}/actions/workflows/mutation-testing.yml/runs?branch=main&status=completed",
        "workflow_runs",
        since,
        "created_at",
    )
    # A measured below-floor result is still a measurement, even if the workflow failed.
    eligible = {
        item["id"]: item
        for item in runs
        if item.get("head_branch") == "main" and item.get("event") in ("schedule", "workflow_dispatch")
    }
    seen = set()
    for art in artifacts:  # newest first by creation time
        if art["name"] != MUTATION_ARTIFACT or art.get("expired") or not in_window(art.get("created_at"), since):
            continue
        run_id = art["workflow_run"]["id"]
        if run_id not in eligible or run_id in seen:
            continue
        seen.add(run_id)
        if _download_artifact(run, repo, out, MUTATION_ARTIFACT, run_id, failures):
            path = out / ARTIFACTS_DIR / MUTATION_ARTIFACT / str(run_id)
            if _mutation_report_score(path) is not None:
                return [{"id": run_id, "head_sha": eligible[run_id].get("head_sha")}]
    return []


def fetch(run: Runner, repo: str, window_days: int, out: Path, now: Optional[datetime] = None) -> Json:
    now = now or datetime.now(timezone.utc)
    since = now - timedelta(days=window_days)
    history = fetch_history(run, repo, window_days, now)
    artifacts = gh_pages(run, f"repos/{repo}/actions/artifacts", "artifacts", since, "created_at")
    api_fuzz_main = gh_pages(
        run,
        f"repos/{repo}/actions/workflows/api-fuzz.yml/runs?branch=main&status=completed",
        "workflow_runs",
        since,
        "created_at",
    )
    main_ids = [r["id"] for r in history["ci_runs"] if r.get("head_branch") == "main" and r.get("event") == "push"]
    main_ids += [r["id"] for r in api_fuzz_main if r.get("event") in ("push", "schedule", "workflow_dispatch")]
    failures: Failures = {}
    chosen = {}
    for name, run_ids in select_artifacts(artifacts, since, main_ids).items():
        if done := [i for i in run_ids if _download_artifact(run, repo, out, name, i, failures)]:
            chosen[name] = done
    history["mutation_runs"] = _fetch_mutation(run, repo, out, artifacts, since, failures)
    if history["mutation_runs"]:
        chosen[MUTATION_ARTIFACT] = [history["mutation_runs"][0]["id"]]
    if smoke_ids := _fetch_smoke(run, repo, out, history["smoke_runs"], since, failures):
        chosen[SMOKE_ARTIFACT] = smoke_ids
    newest_main = next(
        (
            r
            for r in history["ci_runs"]
            if r.get("event") == "push" and r.get("head_branch") == "main" and r.get("conclusion") == "success"
        ),
        None,
    )
    history["source"] = {
        "ci_run_id": str(newest_main["id"]) if newest_main else None,
        "ci_run_url": f"https://github.com/{repo}/actions/runs/{newest_main['id']}" if newest_main else None,
        "revision": newest_main.get("head_sha") if newest_main else None,
    }
    history["downloaded_artifacts"] = chosen
    history["failed_downloads"] = failures
    out.mkdir(parents=True, exist_ok=True)
    (out / HISTORY_FILE).write_text(json.dumps(history, indent=2) + "\n", encoding="utf-8")
    return history


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #
def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    f = sub.add_parser("fetch", help="download GitHub history and CI evidence artifacts")
    f.add_argument("--repo", required=True)
    f.add_argument("--window-days", type=int, default=DEFAULT_WINDOW_DAYS)
    f.add_argument("--out", type=Path, required=True)
    b = sub.add_parser("build", help="compute the metrics JSON from fetched inputs")
    b.add_argument("--input", type=Path, required=True)
    b.add_argument("--quarantine", type=Path, default=REPO_ROOT / ".qa" / "quarantine.json")
    b.add_argument("--output-json", type=Path, required=True)
    b.add_argument("--output-markdown", type=Path)
    args = parser.parse_args(argv)
    if args.cmd == "fetch":
        fetch(gh, args.repo, args.window_days, args.out)
        return 0
    report = build(args.input, _read_json(args.quarantine))
    args.output_json.parent.mkdir(parents=True, exist_ok=True)
    args.output_json.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    if args.output_markdown:
        args.output_markdown.write_text(render_markdown(report), encoding="utf-8")
    print(render_markdown(report))
    return 0


if __name__ == "__main__":
    sys.exit(main())
