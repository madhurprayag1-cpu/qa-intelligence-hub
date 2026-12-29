"""Read-only observation freshness and revision-bound measurement validation.

GitHub Actions run status alone is not proof that an observation ran. A PASS
requires the successful measured-PASS marker and enforcement step; a measured
failure has a distinct marker. Checkout SHA never substitutes for serving SHA.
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
LLM_JOB = "Live LLM RAG evaluation (budgeted)"
LLM_DISABLED_JOB = "Live evaluation disabled by owner opt-out"
MONITORS = (
    ("uptime-probe.yml", "Probe /health/ready", 1),
    ("post-deploy-smoke.yml", "Smoke deployed app", 9),
    ("db-health.yml", "Database size and slow queries", 36),
    ("nightly-llm-eval.yml", LLM_JOB, 40),
)


def sha_ok(value: object) -> bool:
    return isinstance(value, str) and FULL_SHA.fullmatch(value) is not None


def _timestamp(value):
    if not isinstance(value, str):
        return None
    try:
        stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return stamp.astimezone(UTC) if stamp.tzinfo is not None and stamp.utcoffset() is not None else None
    except (ValueError, OverflowError):
        return None


def _step(job, name):
    steps = job.get("steps")
    if not isinstance(steps, list):
        return None
    matches = [s for s in steps if isinstance(s, dict) and s.get("name") == name]
    return matches[0].get("conclusion") if len(matches) == 1 else None


def assess(run, jobs, job_name, max_age_hours, now, expected_sha=None):
    """Use the latest scheduled main run only. Never substitute an older green run."""
    if (
        not isinstance(run, dict)
        or run.get("status") != "completed"
        or run.get("event") != "schedule"
        or run.get("head_branch") != "main"
    ):
        return "NOT_MEASURED", "no completed latest scheduled main run"
    created, updated = _timestamp(run.get("created_at")), _timestamp(run.get("updated_at"))
    if created is None or updated is None or created > updated:
        return "NOT_MEASURED", "invalid observation timestamp"
    if not all(0 <= (now - stamp).total_seconds() <= max_age_hours * 3600 for stamp in (created, updated)):
        return "NOT_MEASURED", "stale or future observation"
    if not sha_ok(run.get("head_sha")) or (expected_sha and run["head_sha"] != expected_sha):
        return "NOT_MEASURED", "run checkout SHA missing or mismatched"
    if not isinstance(jobs, list):
        return "NOT_MEASURED", "missing job metadata"
    matches = [job for job in jobs if isinstance(job, dict) and job.get("name") == job_name]
    if len(matches) != 1:
        return "NOT_MEASURED", "measurement job missing or ambiguous"
    job = matches[0]
    if job_name == LLM_JOB:
        disabled = [item for item in jobs if isinstance(item, dict) and item.get("name") == LLM_DISABLED_JOB]
        if disabled:
            if (
                len(disabled) == 1
                and disabled[0].get("status") == "completed"
                and disabled[0].get("conclusion") == "success"
                and job.get("status") == "completed"
                and job.get("conclusion") == "skipped"
                and run.get("conclusion") == "success"
            ):
                return "DISABLED", "explicit scheduled owner opt-out; no provider called"
            # The disabled marker legitimately exists as a skipped job when enabled.
            if len(disabled) != 1 or disabled[0].get("conclusion") != "skipped":
                return "NOT_MEASURED", "ambiguous LLM opt-out status"
    if job.get("status") != "completed":
        return "NOT_MEASURED", "measurement job did not complete"
    passed = _step(job, "Verify monitoring measurement")
    failed = _step(job, "Record measured failure")
    enforced = _step(job, "Enforce monitoring observation")
    if (
        passed == "success"
        and failed == "skipped"
        and enforced == "success"
        and job.get("conclusion") == "success"
        and run.get("conclusion") == "success"
    ):
        return "PASS", "fresh, measured scheduled observation"
    if (
        passed == "skipped"
        and failed == "success"
        and enforced == "failure"
        and job.get("conclusion") == "failure"
        and run.get("conclusion") == "failure"
    ):
        return "FAIL", "fresh, explicitly measured monitor failure"
    return "NOT_MEASURED", "missing, contradictory or incomplete measured outcome"


def _smoke_verdict(report):
    counts = report.get("summary")
    checks = report.get("checks")
    if not isinstance(counts, dict) or not isinstance(checks, list) or not checks:
        return "NOT_MEASURED"
    if any(
        not isinstance(check, dict)
        or not isinstance(check.get("name"), str)
        or not check["name"]
        or type(check.get("passed")) is not bool
        or type(check.get("blocking")) is not bool
        for check in checks
    ):
        return "NOT_MEASURED"
    if len({check["name"] for check in checks}) != len(checks) or not any(check["blocking"] for check in checks):
        return "NOT_MEASURED"
    observed = {
        "total": len(checks),
        "passed": sum(check["passed"] for check in checks),
        "failed": sum(not check["passed"] and check["blocking"] for check in checks),
        "warnings": sum(not check["passed"] and not check["blocking"] for check in checks),
    }
    if any(type(counts.get(key)) is not int or counts[key] != value for key, value in observed.items()):
        return "NOT_MEASURED"
    if report.get("verdict") == "FAIL" and observed["failed"] > 0:
        return "FAIL"
    if report.get("verdict") == "PASS" and not observed["failed"] and observed["passed"] > 0:
        return "PASS"
    return "NOT_MEASURED"


def _llm_verdict(report):
    total, evaluated, passed = (report.get(key) for key in ("total_cases", "evaluated_cases", "passed_cases"))
    cases = report.get("cases")
    if (
        any(type(value) is not int for value in (total, evaluated, passed))
        or total <= 0
        or evaluated != total
        or not 0 <= passed <= total
        or report.get("not_run_cases") != []
        or not isinstance(cases, list)
        or len(cases) != total
        or any(
            not isinstance(case, dict)
            or not isinstance(case.get("id"), str)
            or not case["id"]
            or type(case.get("passed")) is not bool
            for case in cases
        )
    ):
        return "NOT_MEASURED"
    if len({case["id"] for case in cases}) != total or sum(case["passed"] for case in cases) != passed:
        return "NOT_MEASURED"
    return {"passed": "PASS", "failed": "FAIL"}.get(report.get("status"), "NOT_MEASURED")


def report_status(kind, report, expected_sha=None):
    """Validate accountable case records and report identity. Do not infer success."""
    if not isinstance(report, dict):
        return "NOT_MEASURED", "unknown"
    if kind == "smoke":
        revision, status = report.get("served_revision"), _smoke_verdict(report)
    elif kind == "llm":
        metadata = report.get("metadata")
        revision = metadata.get("revision") if isinstance(metadata, dict) else None
        status = _llm_verdict(report)
    else:
        raise ValueError("unknown report kind")
    if not sha_ok(revision) or (expected_sha and revision != expected_sha):
        return "NOT_MEASURED", revision if sha_ok(revision) else "unknown"
    return status, revision


def report_current(kind, report, expected_run_id, now):
    """Require fresh evidence produced by this run, not stale artifacts."""
    if not isinstance(report, dict) or not expected_run_id:
        return False
    if kind == "smoke":
        run_id, stamp = report.get("run_id"), report.get("generated_at")
    elif kind == "llm":
        metadata = report.get("metadata", {})
        if not isinstance(metadata, dict):
            return False
        run_id, stamp = metadata.get("run_id"), metadata.get("evaluated_at")
    else:
        return False
    measured = _timestamp(stamp)
    return run_id == expected_run_id and measured is not None and 0 <= (now - measured).total_seconds() <= 3600


def observation(kind, report, *, step_outcome, expected_sha="", before="", after=""):
    """Classify a completed report + actual step status; independently bind serving SHA.

    A routine smoke run brackets the observed deployment with health reads;
    production lag or rollback is informational, not a candidate mismatch.
    An explicit release gate must observe the exact expected SHA and retain it
    after smoke; missing evidence cannot authorize recovery.
    """
    status, revision = report_status(kind, report)
    expected = expected_sha if sha_ok(expected_sha) else ""
    if not isinstance(report, dict) or step_outcome not in ("success", "failure"):
        return "NOT_MEASURED", "unknown", expected or "unknown"
    if kind == "llm":
        if not expected or revision != expected or (status == "PASS" and step_outcome != "success"):
            return "NOT_MEASURED", revision, expected or "unknown"
        return status, revision, expected
    # A report containing real failing check records is a measured failure even
    # when readiness itself prevents revision discovery. It must never recover.
    if _smoke_verdict(report) == "FAIL":
        return "FAIL", revision, expected or (before if sha_ok(before) else "unknown")
    if status != "PASS" or step_outcome != "success":
        return "NOT_MEASURED", revision, expected or "unknown"
    if expected_sha:
        if not expected or not sha_ok(after):
            return "NOT_MEASURED", revision, expected or "unknown"
        if revision != expected or after != expected:
            return "FAIL", revision, expected
        return "PASS", revision, expected
    if not sha_ok(before) or not sha_ok(after) or before != after or revision != after:
        return "NOT_MEASURED", revision, before if sha_ok(before) else "unknown"
    return "PASS", revision, before


def get_json(path, token):
    request = urllib.request.Request(
        "https://api.github.com" + path,
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        },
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
            runs = get_json(
                f"/repos/{repo}/actions/workflows/{workflow}/runs?branch=main&event=schedule&per_page=1", token
            )["workflow_runs"]
            record = runs[0] if runs else None
            jobs = (
                get_json(f"/repos/{repo}/actions/runs/{record['id']}/jobs?filter=latest&per_page=100", token)["jobs"]
                if record
                else []
            )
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
    parser.add_argument("--expected-run-id", default="")
    parser.add_argument("--step-outcome", default="")
    parser.add_argument("--before-revision", default="")
    parser.add_argument("--after-revision", default="")
    args = parser.parse_args()
    if args.report_kind:
        try:
            data = json.loads(args.report_file.read_text(encoding="utf-8"))
            if args.step_outcome:
                if not report_current(args.report_kind, data, args.expected_run_id, datetime.now(UTC)):
                    raise ValueError("Missing current report provenance")
                result = observation(
                    args.report_kind,
                    data,
                    step_outcome=args.step_outcome,
                    expected_sha=args.expected_revision,
                    before=args.before_revision,
                    after=args.after_revision,
                )
            else:
                result = report_status(args.report_kind, data, args.expected_revision)
        except (OSError, ValueError, TypeError, AttributeError):
            result = ("NOT_MEASURED", "unknown", "unknown") if args.step_outcome else ("NOT_MEASURED", "unknown")
        print(" ".join(result))
        return 0  # workflow's mandatory enforcement step uses the recorded verdict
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
    return int(any(state not in ("PASS", "DISABLED") for _, state, _, _ in rows))


if __name__ == "__main__":
    sys.exit(main())
