"""Checks on .github/workflows/migrate-production.yml (wave 16).

Production migrations do not run in the Vercel build; release-production.yml
calls this workflow for the SHA it is about to promote. These tests pin the
safety properties of that workflow: manual dispatch or that one caller only, a
validated full SHA, the secret only through env and never printed, the
checkout of that exact SHA, the green-CI gate before any migration, and one
run at a time.

Plain-text parsing by indentation, like tests/unit/test_ci_hygiene.py: CI's
backend job does not install PyYAML.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = REPO_ROOT / ".github" / "workflows" / "migrate-production.yml"
TEXT = WORKFLOW.read_text(encoding="utf-8")
LINES = TEXT.splitlines()
SECRET = "PRODUCTION_DATABASE_URL"

sys.path.insert(0, str(REPO_ROOT / "qa-engine"))
from action_pins import check_files  # noqa: E402


def _block(lines: list[str], key: str, indent: int) -> list[str]:
    """Lines nested under ``<indent spaces>key:`` (until the next line at that indent or less)."""
    head = " " * indent + key + ":"
    for start, line in enumerate(lines):
        if line.rstrip() == head or line.startswith(head + " "):
            out = []
            for following in lines[start + 1 :]:
                stripped = following.strip()
                if stripped and not stripped.startswith("#") and len(following) - len(following.lstrip()) <= indent:
                    break
                out.append(following)
            return out
    raise AssertionError(f"no '{key}:' at indent {indent}")


def _keys(lines: list[str], indent: int) -> list[str]:
    pattern = re.compile(r"^" + " " * indent + r"([A-Za-z0-9_-]+):")
    return [m.group(1) for m in (pattern.match(line) for line in lines) if m]


def _steps(job: str) -> list[str]:
    body = "\n".join(_block(_block(LINES, "jobs", 0), job, 2))
    steps = body.split("\n    steps:\n", 1)[1]
    return [part for part in re.split(r"^      - ", steps, flags=re.M)[1:]]


def _run_script(step: str) -> str:
    match = re.search(r"^        run: ?(.*)$", step, re.M)
    if not match:
        return ""
    if match.group(1).strip() != "|":
        return match.group(1)
    return step[match.end() :]


def _step_index(steps: list[str], needle: str) -> int:
    hits = [i for i, step in enumerate(steps) if needle in step]
    assert len(hits) == 1, f"expected exactly one step containing {needle!r}, got {hits}"
    return hits[0]


MIGRATE_STEPS = _steps("migrate")


def test_triggered_only_by_manual_dispatch_or_the_release_workflow():
    assert _keys(_block(LINES, "on", 0), 2) == ["workflow_dispatch", "workflow_call"]
    call = "uses: ./.github/workflows/migrate-production.yml"
    callers = [p.name for p in WORKFLOW.parent.glob("*.yml") if call in p.read_text(encoding="utf-8")]
    assert callers == ["release-production.yml"]


def test_sha_input_is_required_string():
    sha = _block(_block(_block(LINES, "on", 0), "inputs", 4), "sha", 6)
    assert "        required: true" in sha
    assert "        type: string" in sha


def test_mode_input_is_a_check_or_apply_choice_defaulting_to_apply():
    mode = _block(_block(_block(LINES, "on", 0), "inputs", 4), "mode", 6)
    assert "        type: choice" in mode
    assert "        default: apply" in mode
    assert "        options: [check, apply]" in mode
    assert _keys(_block(_block(LINES, "on", 0), "inputs", 4), 6) == ["sha", "mode"]


def test_sha_is_validated_as_40_lowercase_hex_and_fails_otherwise():
    step = MIGRATE_STEPS[0]
    assert "Validate inputs" in step
    script = _run_script(step)
    assert "grep -Eqx '[0-9a-f]{40}'" in script
    failure = script.split("grep -Eqx '[0-9a-f]{40}'", 1)[1].split("fi", 1)[0]
    assert "::error" in failure and "exit 1" in failure


def test_secret_reaches_steps_only_through_env():
    uses = [(i, line) for i, line in enumerate(LINES) if f"secrets.{SECRET}" in line]
    assert uses, "the workflow must read the PRODUCTION_DATABASE_URL secret"
    for index, line in uses:
        assert line.strip() == f"{SECRET}: ${{{{ secrets.{SECRET} }}}}", line
        indent = len(line) - len(line.lstrip())
        parent = next(p for p in reversed(LINES[:index]) if p.strip() and len(p) - len(p.lstrip()) < indent)
        assert parent.strip() == "env:", f"secret outside an env: block: {line}"
    for step in MIGRATE_STEPS:
        assert "${{" not in _run_script(step), "no ${{ }} expression may be expanded inside run:"


def test_secret_value_is_never_printed():
    for step in MIGRATE_STEPS:
        for line in _run_script(step).splitlines():
            if re.search(r"\b(echo|printf|cat|env|printenv|set -x)\b", line):
                assert not re.search(r"\$\{?(PRODUCTION_)?DATABASE_URL\b", line), line
    assert "printenv" not in TEXT and "set -x" not in TEXT


def test_missing_secret_fails_with_a_clear_error():
    step = MIGRATE_STEPS[_step_index(MIGRATE_STEPS, "secret is not set")]
    script = _run_script(step)
    assert f'if [ -z "${SECRET}" ]' in script
    assert f'echo "::error::{SECRET} secret is not set"' in script
    assert "exit 1" in script


def test_checkout_uses_the_validated_input_sha_without_credentials():
    step = MIGRATE_STEPS[_step_index(MIGRATE_STEPS, "actions/checkout@")]
    assert "ref: ${{ steps.inputs.outputs.sha }}" in step
    assert "persist-credentials: false" in step
    assert _step_index(MIGRATE_STEPS, "Validate inputs") < _step_index(MIGRATE_STEPS, "actions/checkout@")


def test_sha_must_be_on_the_default_branch():
    step = MIGRATE_STEPS[_step_index(MIGRATE_STEPS, "merge-base --is-ancestor")]
    assert 'git merge-base --is-ancestor "$SHA" "origin/$DEFAULT_BRANCH"' in _run_script(step)
    assert "exit 1" in _run_script(step)


def test_green_ci_gate_runs_before_migration():
    gate = _step_index(MIGRATE_STEPS, "Require green CI on the exact SHA")
    migrate = _step_index(MIGRATE_STEPS, "vercel_migrate.py --")
    assert gate < migrate
    gate_step = MIGRATE_STEPS[gate]
    assert '--repo "$GITHUB_REPOSITORY" --sha "$SHA"' in _run_script(gate_step)
    assert "GITHUB_TOKEN: ${{ github.token }}" in gate_step
    # No `|| true` or continue-on-error: a non-zero exit fails the job.
    assert "|| true" not in gate_step and "continue-on-error" not in gate_step


def test_migration_command_uses_production_env_and_mode():
    step = MIGRATE_STEPS[_step_index(MIGRATE_STEPS, "vercel_migrate.py --")]
    assert (
        'cd backend && VERCEL_ENV=production DATABASE_URL="$PRODUCTION_DATABASE_URL" '
        "python3 vercel_migrate.py --${MODE}"
    ) in _run_script(step)
    assert "MODE: ${{ steps.inputs.outputs.mode }}" in step
    assert "continue-on-error" not in step


def test_one_run_at_a_time_and_never_cancelled():
    concurrency = _block(LINES, "concurrency", 0)
    assert "  group: migrate-production" in concurrency
    assert "  cancel-in-progress: false" in concurrency


def test_permissions_are_minimal():
    top = [line for line in _block(LINES, "permissions", 0) if line.strip() and not line.lstrip().startswith("#")]
    assert top == ["  contents: read"]
    job_permissions = [
        line.split("#")[0].rstrip() for line in _block(_block(_block(LINES, "jobs", 0), "migrate", 2), "permissions", 4)
    ]
    assert [line for line in job_permissions if line] == [
        "      contents: read",
        "      checks: read",
        "      actions: read",
    ]
    writes = [line.strip() for line in LINES if re.search(r":\s*write\b", line)]
    assert writes == ["issues: write", "issues: write"], (
        "only the two mutually exclusive reusable alert jobs may write (issues)"
    )


def test_migrate_job_has_a_timeout_and_summary():
    job = "\n".join(_block(_block(LINES, "jobs", 0), "migrate", 2))
    match = re.search(r"^    timeout-minutes: (\d+)$", job, re.M)
    assert match and 0 < int(match.group(1)) <= 30
    summary = MIGRATE_STEPS[-1]
    assert "if: always()" in summary
    assert "GITHUB_STEP_SUMMARY" in _run_script(summary)
    for value in ("INPUT_SHA: ${{ inputs.sha }}", "INPUT_MODE: ${{ inputs.mode }}", "RESULT: ${{ job.status }}"):
        assert value in summary


def test_failure_alert_uses_the_shared_workflow():
    jobs = _block(LINES, "jobs", 0)
    for name, mode, source in (
        ("alert", "apply", "migrate-production"),
        ("alert-check", "check", "migrate-production-check"),
    ):
        alert = "\n".join(_block(jobs, name, 2))
        assert "uses: ./.github/workflows/slack-alert.yml" in alert
        assert f"source: {source}\n" in alert
        assert f"inputs.mode == '{mode}'" in alert
        assert "github.ref == 'refs/heads/main'" in alert
        assert "needs.migrate.result == 'success' && needs.migrate.outputs.sha == inputs.sha" in alert
        assert "revision: ${{ needs.migrate.outputs.sha }}" in alert


def test_actions_are_pinned_to_shas():
    assert check_files([WORKFLOW]) == []


def test_recheck_immediately_precedes_migration():
    before = _step_index(MIGRATE_STEPS, "Recheck exact candidate immediately before migration")
    migration = _step_index(MIGRATE_STEPS, "vercel_migrate.py --")
    assert before + 1 == migration
    assert "check_sha_green.py" in MIGRATE_STEPS[before]
    assert 'test "$tip" = "$SHA"' in MIGRATE_STEPS[before]


def test_each_migration_gate_uses_fresh_runner_local_evidence_and_the_independent_consumer():
    for name in ("Require green CI on the exact SHA", "Recheck exact candidate immediately before migration"):
        script = _run_script(MIGRATE_STEPS[_step_index(MIGRATE_STEPS, name)])
        assert 'manifest="$RUNNER_TEMP/release-evidence.json"' in script
        assert 'rm -f "$manifest"' in script
        assert '--manifest "$manifest"' in script
        assert "--require-staging" in script
        assert 'python3 -I -S - "$SHA" "$manifest"' in script
        assert script.index('rm -f "$manifest"') < script.index('--manifest "$manifest"')
        assert script.index('--manifest "$manifest"') < script.index("validate_candidate_manifest")
        assert "required_checks=REQUIRED_CHECKS" in script
        assert "continue-on-error" not in script and "|| true" not in script
