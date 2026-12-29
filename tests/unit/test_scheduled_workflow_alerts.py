"""Every scheduled workflow alerts on failure (gap review M9).

A scheduled run has no pull request and nobody watching it, so a failure is
silent unless the workflow ends with the shared alert job
(.github/workflows/slack-alert.yml, docs/ALERTING.md). That job opens one
`qa-alert` issue per source and posts to Slack only when the issue opens or
closes, so the owner gets one message per incident, not one per run.

Plain-text checks; no PyYAML (CI's backend job does not install it).
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from tests.helpers.workflows import workflow_jobs as _jobs

REPO_ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS = REPO_ROOT / ".github" / "workflows"
ALERTING_DOC = (REPO_ROOT / "docs" / "ALERTING.md").read_text(encoding="utf-8")

SHARED_ALERT = "uses: ./.github/workflows/slack-alert.yml"
SOURCE_PATTERN = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")

# Scheduled workflows that deliberately have no alert job, with the reason.
# Keep this list short: each entry is a scheduled run that can fail silently.
NO_ALERT = {
    # Read-only weekly report (actions: read, contents: read, pinned by
    # tests/unit/test_slo_report.py). Its input, the uptime probe, alerts.
    "slo-report.yml": "read-only report; the uptime probe it reads alerts",
}


def _trigger_block(text: str) -> str:
    return text.split("\njobs:\n", 1)[0]


def _is_scheduled(text: str) -> bool:
    return re.search(r"^  schedule:\s*$", _trigger_block(text), re.M) is not None


def _has_trigger(text: str, event: str) -> bool:
    return re.search(rf"^  {event}:", _trigger_block(text), re.M) is not None


def _alert_jobs(text: str) -> dict[str, str]:
    return {name: block for name, block in _jobs(text).items() if SHARED_ALERT in block}


def _condition(block: str) -> str:
    """The job's `if:` expression, folded onto one line."""
    match = re.search(r"^    if:(.*?)(?=^    [a-z-]+:)", block, re.M | re.S)
    assert match, "alert job has no `if:`"
    return " ".join(match.group(1).replace(">-", " ").split())


WORKFLOW_FILES = sorted(p.name for p in WORKFLOWS.glob("*.yml"))
SCHEDULED = [n for n in WORKFLOW_FILES if _is_scheduled((WORKFLOWS / n).read_text(encoding="utf-8"))]
ALERTED = [n for n in SCHEDULED if n not in NO_ALERT]


def test_scheduled_workflows_are_found():
    # The audit's three silent ones must be covered by the checks below.
    for name in ("dast-zap.yml", "nightly-cross-browser.yml", "branch-cleanup.yml"):
        assert name in ALERTED
    assert len(ALERTED) >= 14


def test_no_alert_exemptions_are_not_stale():
    for name, reason in NO_ALERT.items():
        text = (WORKFLOWS / name).read_text(encoding="utf-8")
        assert reason
        assert _is_scheduled(text), f"{name} is no longer scheduled: drop its exemption"
        assert not _alert_jobs(text), f"{name} now alerts: drop its exemption"


@pytest.mark.parametrize("name", ALERTED)
def test_scheduled_workflow_has_the_shared_alert_job(name):
    text = (WORKFLOWS / name).read_text(encoding="utf-8")
    alerts = _alert_jobs(text)
    if name == "post-deploy-smoke.yml":
        assert set(alerts) == {"alert", "release-alert"}
        routine, explicit = alerts["alert"], alerts["release-alert"]
        routine_condition, explicit_condition = _condition(routine), _condition(explicit)
        assert "source: post-deploy-smoke\n" in routine
        assert "source: post-deploy-smoke-release\n" in explicit
        assert "github.event_name == 'schedule'" in routine_condition
        assert "github.event_name == 'schedule'" not in explicit_condition
        assert "github.event_name == 'repository_dispatch'" in explicit_condition
        assert "github.event_name == 'repository_dispatch'" not in routine_condition
        assert "expected_revision == ''" in routine_condition
        assert "expected_revision != ''" in explicit_condition
        for extra in (routine, explicit):
            guard = _condition(extra)
            assert "github.ref == 'refs/heads/main'" in guard
            assert "always()" in guard and ".result != 'skipped'" in guard
            assert re.search(r"^    permissions:\n      contents: read\n      issues: write\n", extra, re.M)
            assert "SLACK_WEBHOOK_URL: ${{ secrets.SLACK_WEBHOOK_URL }}" in extra
            assert extra.count("needs: smoke") == 1
        block = routine
    else:
        assert len(alerts) == 1, f"{name}: expected one job that {SHARED_ALERT}"
        block = next(iter(alerts.values()))

    needs = re.search(r"^    needs: *(.+)$", block, re.M)
    assert needs, f"{name}: alert job must `needs:` the checked job"
    checked = re.findall(r"[A-Za-z0-9_-]+", needs.group(1))
    for job in checked:
        assert job in _jobs(text), f"{name}: alert needs unknown job {job}"
    result = re.search(r"^      result: (.+)$", block, re.M)
    assert result and "${{" in result.group(1) and "needs." in result.group(1), name

    condition = _condition(block)
    # Runs after a failed job, but not when the checked job never ran.
    assert "always()" in condition, f"{name}: {condition}"
    assert ".result != 'skipped'" in condition, f"{name}: {condition}"
    # Scheduled runs alert.
    assert "github.event_name == 'schedule'" in condition or "github.event_name != 'pull_request'" in condition, (
        f"{name}: scheduled runs must alert: {condition}"
    )
    # Pull requests are validation runs and never alert.
    if _has_trigger(text, "pull_request"):
        assert "== 'pull_request'" not in condition
        assert "github.event_name != 'pull_request'" in condition or "github.event_name == '" in condition, (
            f"{name}: pull request runs must not alert: {condition}"
        )

    # Least privilege on the job that writes issues; the secret passed explicitly.
    assert re.search(r"^    permissions:\n      contents: read\n      issues: write\n", block, re.M), name
    assert "SLACK_WEBHOOK_URL: ${{ secrets.SLACK_WEBHOOK_URL }}" in block


def test_alert_sources_are_valid_unique_and_documented():
    sources: dict[str, str] = {}
    for name in WORKFLOW_FILES:
        for block in _alert_jobs((WORKFLOWS / name).read_text(encoding="utf-8")).values():
            source = re.search(r"^      source: *(\S+)$", block, re.M).group(1)
            assert SOURCE_PATTERN.fullmatch(source), (name, source)
            assert source not in sources, f"{name} reuses alert source {source} of {sources.get(source)}"
            sources[source] = name
            # docs/ALERTING.md lists every wired workflow and its source.
            assert f"| {name} | `{source}` |" in ALERTING_DOC, f"docs/ALERTING.md misses {name}"
    for name in ALERTED:
        assert name in sources.values()


def test_alerting_doc_lists_the_exemptions():
    for name in NO_ALERT:
        assert name in ALERTING_DOC.split("Not wired:", 1)[1]
