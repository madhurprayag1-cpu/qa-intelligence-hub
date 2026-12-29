"""Read-only observation freshness and exact-revision report checks.

Run metadata is not proof of the deployed SHA. A PASS here means a current
observation was measured; only the smoke artifact certifies a serving revision.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.request
from datetime import UTC, datetime
from pathlib import Path

FULL_SHA = re.compile(r"[0-9a-f]{40}")
MONITORS = (
    ("uptime-probe.yml", "Probe /health/ready", 1),
    ("post-deploy-smoke.yml", "Smoke deployed app", 9),
    ("db-health.yml", "Database size and slow queries", 36),
    ("nightly-llm-eval.yml", "Live LLM RAG evaluation (budgeted)", 40),
)


def sha_ok(value: object) -> bool:
    return isinstance(value, str) and FULL_SHA.fullmatch(value) is not None


def assess(run, jobs, job_name, max_age_hours, now, expected_sha=None):
    """Use the latest scheduled run only. Never substitute an older green run."""
    if not isinstance(run, dict) or run.get("status") != "completed":
        return "NOT_MEASURED", "no completed latest scheduled run"
    try:
        created = datetime.fromisoformat(run["created_at"].replace("Z", "+00:00"))
        updated = datetime.fromisoformat(run["updated_at"].replace("Z", "+00:00"))
        age = (now - created).total_seconds()
        age_updated = (now - updated).total_seconds()
    except (KeyError, TypeError, ValueError, AttributeError):
        return "NOT_MEASURED", "invalid observation timestamp"
    if not 0 <= age <= max_age_hours * 3600 or not 0 <= age_updated <= max_age_hours * 3600:
        return "NOT_MEASURED", "stale or future observation"
    if not sha_ok(run.get("head_sha")) or (expected_sha and run["head_sha"] != expected_sha):
        return "NOT_MEASURED", "run checkout SHA missing or mismatched"
    matches = [job for job in jobs if job.get("name") == job_name]
    if len(matches) != 1:
        return "NOT_MEASURED", "measurement job missing or ambiguous"
    job = matches[0]
    steps = [s for s in job.get("steps", []) if s.get("name") == "Verify monitoring measurement"]
    if len(steps) != 1 or steps[0].get("conclusion") != "success":
        return "NOT_MEASURED", "measurement verification missing or incomplete"
    if job.get("conclusion") == "success" and run.get("conclusion") == "success":
        return "PASS", "fresh, measured scheduled observation"
    if job.get("conclusion") == "failure":
        return "FAIL", "measured monitor job failed"
    return "NOT_MEASURED", "observation did not finish successfully"


def report_status(kind, report, expected_sha=None):
    """Validate report identity and nonempty evidence. Do not infer success."""
    if not isinstance(report, dict):
        return "NOT_MEASURED", "unknown"
    if kind == "smoke":
        revision = report.get("served_revision")
        counts = report.get("summary", {})
        if not isinstance(counts, dict):
            return "NOT_MEASURED", "unknown"
        total, passed, failed = (counts.get(k) for k in ("total", "passed", "failed"))
        if (
            not sha_ok(revision)
            or (expected_sha and revision != expected_sha)
            or any(type(n) is not int for n in (total, passed, failed))
            or total <= 0 or min(passed, failed) < 0 or passed + failed > total
        ):
            return "NOT_MEASURED", revision if sha_ok(revision) else "unknown"
        if report.get("verdict") == "FAIL" and failed > 0:
            return "FAIL", revision
        if report.get("verdict") == "PASS" and failed == 0 and passed == total:
            return "PASS", revision
        return "NOT_MEASURED", revision
    if kind == "llm":
        metadata = report.get("metadata", {})
        revision = metadata.get("revision") if isinstance(metadata, dict) else None
        evaluated, total = report.get("evaluated_cases"), report.get("total_cases")
        if (
            not sha_ok(revision)
            or (expected_sha and revision != expected_sha)
            or type(total) is not int or type(evaluated) is not int
            or total <= 0 or evaluated != total
        ):
            return "NOT_MEASURED", revision if sha_ok(revision) else "unknown"
        if report.get("status") == "passed":
            return "PASS", revision
        if report.get("status") == "failed":
            return "FAIL", revision
        return "NOT_MEASURED", revision
    raise ValueError("unknown report kind")


def get_json(path, token):
    request = urllib.request.Request(
        "https://api.github.com" + path,
        headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
                 "X-GitHub-Api-Version": "2022-11-28"},
    )
    with urllib.request.urlopen(request, timeout=20) as response:
        return json.load(response)


def monitor_report(repo, token, branch="main"):
    """Query only Actions run/job metadata, never production or a provider."""
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repo):
        raise ValueError("invalid repository")
    if branch != "main":
        raise ValueError("only main monitoring history is supported")
    now = datetime.now(UTC)
    rows = []
    for workflow, job_name, max_age in MONITORS:
        try:
            runs = get_json(f"/repos/{repo}/actions/workflows/{workflow}/runs"
                            "?branch=main&event=schedule&per_page=1", token)["workflow_runs"]
            record = runs[0] if runs else None
            jobs = get_json(f"/repos/{repo}/actions/runs/{record['id']}/jobs", token)["jobs"] if record else []
            state, reason = assess(record, jobs, job_name, max_age, now)
            link = f"https://github.com/{repo}/actions/runs/{record['id']}" if record else ""
        except (OSError, ValueError, TypeError, KeyError, IndexError):
            state, reason, link = "NOT_MEASURED", "Actions metadata unavailable", ""
        rows.append((workflow, state, reason, link))
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report-kind", choices=("smoke", "llm"))
    parser.add_argument("--report-file", type=Path)
    parser.add_argument("--expected-revision", default="")
    args = parser.parse_args()
    if args.report_kind:
        try:
            data = json.loads(args.report_file.read_text(encoding="utf-8"))
            status, revision = report_status(args.report_kind, data, args.expected_revision)
        except (OSError, ValueError, TypeError, AttributeError):
            status, revision = "NOT_MEASURED", "unknown"
        print(f"{status} {revision}")
        return 0
    token, repo = os.environ.get("GITHUB_TOKEN"), os.environ.get("GITHUB_REPOSITORY")
    if not token or not repo:
        print("## Monitor freshness: NOT_MEASURED (Actions read credentials absent)")
        return 1
    rows = monitor_report(repo, token)
    print("## Monitor observation freshness (checkout SHA is not serving SHA)")
    print("| Monitor | State | Evidence |")
    print("|---|---|---|")
    for workflow, state, reason, link in rows:
        source = f"[run]({link})" if link else "-"
        print(f"| {workflow} | {state} | {reason}; {source} |")
    return int(any(state != "PASS" for _, state, _, _ in rows))


if __name__ == "__main__":
    sys.exit(main())
