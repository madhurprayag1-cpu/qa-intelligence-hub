"""The automatic production release: scripts/vercel_release.py and its workflow.

No network: every Vercel API call goes through a fake.
"""

import importlib.util
import json
import re
import subprocess
import sys
import textwrap
from datetime import datetime, timezone
from pathlib import Path

import pytest
from tests.helpers.workflows import workflow_jobs

REPO_ROOT = Path(__file__).resolve().parents[2]
_SPEC = importlib.util.spec_from_file_location("vercel_release", REPO_ROOT / "scripts" / "vercel_release.py")
release = importlib.util.module_from_spec(_SPEC)
sys.modules["vercel_release"] = release
_SPEC.loader.exec_module(release)

SHA, OLD_SHA = "a" * 40, "b" * 40
NEW, OLD = "dpl_newnewnewnew", "dpl_oldoldoldold"
DOMAIN = "app.example.test"
TOKEN = "test-token-not-real"


def _build(state="READY", sha=SHA, uid=NEW, target="production", created=1):
    return {"uid": uid, "readyState": state, "target": target, "created": created, "meta": {"githubCommitSha": sha}}


def _serving(deployment, sha):
    return {
        "id": deployment,
        "readyState": "READY",
        "target": "production",
        "projectId": "prj_x",
        "meta": {"githubCommitSha": sha},
    }


class FakeVercel:
    def __init__(self, *polls, serving=None, promote=201):
        self.polls, self.promote = list(polls), promote
        self.serving = serving if serving is not None else (200, _serving(OLD, OLD_SHA))
        self.deployments = {OLD: _serving(OLD, OLD_SHA), NEW: _serving(NEW, SHA)}
        self.calls = []

    def __call__(self, method, url, token):
        assert token == TOKEN and "teamId=team_x" in url
        path = url.split("api.vercel.com", 1)[1].split("?")[0]
        self.calls.append((method, path))
        if path == "/v7/deployments":
            return 200, {"deployments": self.polls.pop(0) if len(self.polls) > 1 else self.polls[0]}
        if method == "POST":
            if self.promote in (201, 202):
                self.serving = (200, self.deployments[path.rsplit("/", 1)[1]])
            return self.promote, None
        if path == f"/v13/deployments/{DOMAIN}":
            return self.serving
        if path.startswith("/v13/deployments/"):
            deployment = self.deployments.get(path.rsplit("/", 1)[1])
            return (200, deployment) if deployment else (404, None)
        raise AssertionError(f"unexpected Vercel API call {method} {path}")

    @property
    def promoted(self):
        return [path.rsplit("/", 1)[1] for method, path in self.calls if method == "POST"]


@pytest.fixture
def run(tmp_path):
    def _run(fake, *argv, **env):
        output = tmp_path / "output"
        environ = {
            "VERCEL_TOKEN": TOKEN,
            "VERCEL_PROJECT_ID": "prj_x",
            "VERCEL_TEAM_ID": "team_x",
            "PRODUCTION_DOMAIN": DOMAIN,
            "GITHUB_OUTPUT": str(output),
            **env,
        }
        argv = argv or ("promote", "--sha", SHA, "--polls", "3")
        code = release.main(list(argv), call=fake, environ=environ, sleep=lambda _s: None)
        return code, output.read_text() if output.exists() else ""

    return _run


def test_promotes_the_build_of_the_commit_and_records_the_previous_one(run):
    fake = FakeVercel([_build()])
    assert run(fake) == (0, f"previous_id={OLD}\nprevious_sha={OLD_SHA}\n")
    assert fake.promoted == [NEW]


def test_preflight_only_reads_the_exact_ready_build(run):
    fake = FakeVercel([_build()])
    code, output = run(fake, "preflight", "--sha", SHA, "--polls", "1")
    assert code == 0
    assert output == f"target_id={NEW}\nprevious_id={OLD}\nprevious_sha={OLD_SHA}\n"
    assert fake.promoted == []


def test_candidate_or_alias_drift_prevents_promotion(run):
    fake = FakeVercel([_build()])
    assert run(fake, "promote", "--sha", SHA, "--deployment", OLD)[0] == 2
    assert fake.promoted == []
    assert run(fake, "promote", "--sha", SHA, "--expected-previous", NEW)[0] == 2
    assert fake.promoted == []


def test_waits_for_a_build_that_is_missing_or_still_running(run):
    fake = FakeVercel([], [_build("BUILDING")], [_build()])
    assert run(fake)[0] == 0
    assert fake.promoted == [NEW]


@pytest.mark.parametrize("state", ["ERROR", "CANCELED", "BLOCKED", "BUILDING"])
def test_never_promotes_a_build_that_is_not_ready(run, state):
    fake = FakeVercel([_build(state)])
    assert run(fake) == (1, "")
    assert fake.promoted == []


@pytest.mark.parametrize("other", [_build(sha=OLD_SHA), _build(target=None)])
def test_never_promotes_another_commit_or_a_preview(run, other):
    fake = FakeVercel([other])
    assert run(fake)[0] == 1
    assert fake.promoted == []


def test_the_newest_build_of_the_commit_wins(run):
    fake = FakeVercel([_build(uid="dpl_firstfirst1", created=1), _build(created=2)])
    assert run(fake)[0] == 0
    assert fake.promoted == [NEW]


def test_does_nothing_when_production_already_serves_the_build(run):
    fake = FakeVercel([_build()], serving=(200, _serving(NEW, SHA)))
    assert run(fake) == (0, "")
    assert fake.promoted == []


@pytest.mark.parametrize("serving", [(404, None), (200, {}), (200, {"id": OLD, "meta": {}})])
def test_no_promotion_without_a_rollback_target(run, serving):
    fake = FakeVercel([_build()], serving=serving)
    assert run(fake) == (2, "")
    assert fake.promoted == []


def test_a_refused_promotion_fails_but_keeps_the_rollback_target(run):
    code, output = run(FakeVercel([_build()], promote=409))
    assert code == 2
    assert f"previous_id={OLD}" in output


def _rollback_args():
    return (
        "rollback",
        "--to",
        OLD,
        "--expected-candidate",
        NEW,
        "--expected-candidate-sha",
        SHA,
        "--expected-previous-sha",
        OLD_SHA,
    )


def test_rollback_promotes_the_recorded_deployment_only_if_candidate_serves(run):
    fake = FakeVercel([], serving=(200, _serving(NEW, SHA)))
    assert run(fake, *_rollback_args())[0] == 0
    assert fake.promoted == [OLD]


def test_rollback_is_noop_when_recorded_previous_revision_already_serves(run):
    fake = FakeVercel([])
    assert run(fake, *_rollback_args())[0] == 0
    assert fake.promoted == []


@pytest.mark.parametrize(
    "argv",
    [
        ("promote", "--sha", "main"),
        ("promote", "--sha", "A" * 40),
        ("rollback", "--to", "../x"),
        ("rollback", "--to", ""),
    ],
)
def test_bad_input_never_reaches_the_api(run, argv):
    fake = FakeVercel([_build()])
    assert run(fake, *argv)[0] == 2
    assert fake.calls == []


def test_missing_token_is_named_and_the_token_is_never_printed(run, capsys):
    assert run(FakeVercel([_build()]), VERCEL_TOKEN="")[0] == 2
    assert "not set: VERCEL_TOKEN" in capsys.readouterr().err
    run(FakeVercel([_build()]))
    run(FakeVercel([_build()], promote=403))
    captured = capsys.readouterr()
    assert TOKEN not in captured.out + captured.err


# --- the workflow -------------------------------------------------------------

TEXT = (REPO_ROOT / ".github" / "workflows" / "release-production.yml").read_text(encoding="utf-8")
JOBS = workflow_jobs(TEXT)


def test_runs_only_for_main_and_only_while_switched_on():
    triggers = TEXT.split("\non:\n", 1)[1].split("\npermissions:", 1)[0]
    assert triggers.strip() == "push:\n    branches: [main]"
    assert "    if: vars.AUTO_RELEASE_ENABLED == 'true'\n" in JOBS["gate"]


def test_order_is_green_ci_then_migration_then_promotion_then_smoke():
    assert "scripts/check_sha_green.py" in JOBS["gate"]
    assert "    needs: gate\n" in JOBS["preflight"]
    assert "    if: needs.gate.outputs.current == 'true'\n" in JOBS["preflight"]
    assert "    needs: preflight\n" in JOBS["migrate"]
    assert "vercel_release.py preflight" in JOBS["preflight"]
    assert "      sha: ${{ github.sha }}\n      mode: apply\n" in JOBS["migrate"]
    # No `if:` on the job: a failed or skipped migration skips the promotion.
    assert "    needs: [migrate, preflight]\n" in JOBS["release"] and not re.search(r"^    if:", JOBS["release"], re.M)
    assert JOBS["release"].index("vercel_release.py promote") < JOBS["release"].index("deploy_smoke.py")
    assert '--expected-revision "$GITHUB_SHA"' in JOBS["release"]
    assert "continue-on-error" not in TEXT and "|| true" not in TEXT


def test_a_failure_after_the_promotion_rolls_back():
    step = JOBS["release"].split("- name: Roll back", 1)[1].split("- name:", 1)[0]
    assert "if: (failure() || cancelled()) && steps.promote.outputs.previous_id != ''" in step
    assert 'rollback --to "$PREVIOUS_ID"' in step and '--expected-revision "$PREVIOUS_SHA"' in step
    assert '--expected-candidate "$TARGET"' in step
    assert '--expected-candidate-sha "$GITHUB_SHA"' in step
    assert '--expected-previous-sha "$PREVIOUS_SHA"' in step
    assert "TARGET: ${{ needs.preflight.outputs.target }}" in step
    assert "PREVIOUS_ID: ${{ needs.preflight.outputs.previous }}" in step
    assert "PREVIOUS_SHA: ${{ needs.preflight.outputs.previous_sha }}" in step
    assert 'test "$OBSERVED_PREVIOUS_ID" = "$PREVIOUS_ID"' in step
    assert 'test "$OBSERVED_PREVIOUS_SHA" = "$PREVIOUS_SHA"' in step
    assert step.index("vercel_release.py rollback") < step.index("deploy_smoke.py")


def test_one_release_at_a_time_and_never_cancelled():
    assert "concurrency:\n  group: release-production\n  cancel-in-progress: false\n" in TEXT


def test_the_token_is_only_in_the_three_steps_that_need_it():
    assert "    environment: production-release\n" in JOBS["release"]
    lines = [line for line in TEXT.splitlines() if "secrets.VERCEL_TOKEN" in line]
    assert lines == ["          VERCEL_TOKEN: ${{ secrets.VERCEL_TOKEN }}"] * 3


def test_a_failed_release_alerts():
    assert "source: release-production" in JOBS["alert"]
    assert "needs.release.result == 'success' && 'success' || 'failure'" in JOBS["alert"]


def test_release_rechecks_candidate_and_profile_before_promotion():
    release_job = JOBS["release"]
    assert release_job.index("check_sha_green.py") < release_job.index("vercel_release.py promote")
    assert "commits/main" in release_job
    assert '--deployment "$TARGET" --expected-previous "$PREVIOUS"' in release_job
    assert 'SMOKE_RATE_LIMIT_CHECKS: "true"' in release_job


def test_preflight_and_release_reference_the_same_verified_vercel_project_and_team():
    """A typo in the immutable preflight target must block the PR, not production."""
    for job in ("preflight", "release"):
        assert "VERCEL_PROJECT_ID: prj_J9xBHnZBXK0G7SHYXQXpL0OAGDWP" in JOBS[job]
        assert "VERCEL_TEAM_ID: team_tq3IaijQrw6erzZCO7bpgMoe" in JOBS[job]


def _step(job_text, name):
    return job_text.split(f"- name: {name}\n", 1)[1].split("\n      - ", 1)[0]


def _independent_consumer(step):
    assert 'manifest="$RUNNER_TEMP/release-evidence.json"' in step
    assert 'rm -f "$manifest"' in step
    assert '--manifest "$manifest"' in step
    assert "--require-staging" in step
    assert step.index('rm -f "$manifest"') < step.index('--manifest "$manifest"')
    invocation = re.search(r"""python3 -I -S - "\$(?:GITHUB_)?SHA" "\$manifest" <<'PY'""", step)
    assert invocation, "validate the locally generated manifest using the isolated Python interpreter"
    assert step.index('--manifest "$manifest"') < invocation.start()
    source = step[invocation.end() :].split("\n          PY", 1)[0]
    source = textwrap.dedent(source).strip()
    assert "from scripts.check_sha_green import REQUIRED_CHECKS" in source
    assert "from autonomous.release_gate import validate_candidate_manifest" in source
    assert "required_checks=REQUIRED_CHECKS" in source
    assert "download-artifact" not in step
    return source


def _consumer_sources():
    migrate = workflow_jobs((REPO_ROOT / ".github/workflows/migrate-production.yml").read_text(encoding="utf-8"))[
        "migrate"
    ]
    return [
        _independent_consumer(_step(JOBS["gate"], "Require green CI on the exact SHA")),
        _independent_consumer(
            _step(JOBS["release"], "Recheck exact candidate and current main immediately before promotion")
        ),
        _independent_consumer(_step(migrate, "Require green CI on the exact SHA")),
        _independent_consumer(_step(migrate, "Recheck exact candidate immediately before migration")),
    ]


def test_gate_and_both_privileged_paths_run_the_same_independent_consumer():
    sources = _consumer_sources()
    assert all(source == sources[0] for source in sources)


def _candidate_evidence():
    """A real producer on fake GitHub API evidence; never use the network."""
    from scripts.check_sha_green import CHECK_WORKFLOWS, candidate_manifest

    now = datetime.now(timezone.utc)
    repo = "owner/repo"
    runs, metadata = [], {}
    for number, (name, workflow) in enumerate(CHECK_WORKFLOWS.items(), 1):
        run_id = 100 if workflow == "nightly-cross-browser.yml" else number
        runs.append(
            {
                "id": number,
                "name": name,
                "app": {"id": 15368, "slug": "github-actions"},
                "head_sha": SHA,
                "status": "completed",
                "conclusion": "success",
                "completed_at": now.isoformat(),
                "details_url": f"https://github.com/{repo}/actions/runs/{run_id}/job/{number}",
            }
        )
        metadata[run_id] = {
            "path": f".github/workflows/{workflow}",
            "head_sha": SHA,
            "head_branch": "main",
            "repository": {"full_name": repo},
        }
    return candidate_manifest(runs, SHA, repo, metadata.__getitem__, now)


@pytest.mark.parametrize("fault", [None, "wrong-revision", "missing-browser", "wrong-app", "missing-file"])
def test_workflow_embedded_consumer_fails_closed_in_an_isolated_interpreter(tmp_path, fault):
    source = _consumer_sources()[0]
    candidate = _candidate_evidence()
    assert candidate["verdict"] == "GO"
    if fault == "wrong-revision":
        candidate["candidate_sha"] = OLD_SHA
    elif fault == "missing-browser":
        del candidate["checks"]["E2E (webkit)"]
    elif fault == "wrong-app":
        candidate["checks"]["backend"]["app_id"] = 999
    manifest = tmp_path / "release-evidence.json"
    if fault != "missing-file":
        manifest.write_text(json.dumps(candidate), encoding="utf-8")
    # Execute the exact Python program embedded in the workflow. The subprocess
    # never has a GitHub or Vercel credential and never requests a remote API.
    result = subprocess.run(
        [sys.executable, "-I", "-S", "-", SHA, str(manifest)],
        input=source,
        text=True,
        capture_output=True,
        cwd=REPO_ROOT,
        env={},
        check=False,
        timeout=30,
    )
    assert (result.returncode == 0) == (fault is None), result.stdout + result.stderr
    if fault is not None:
        assert "Release CI evidence rejected" in result.stderr or "FileNotFoundError" in result.stderr


def test_preflight_uses_the_actual_prior_revision_read_only_smoke_before_migration():
    preflight = JOBS["preflight"]
    assert "previous_sha: ${{ steps.build.outputs.previous_sha }}" in preflight
    smoke = _step(preflight, "Verify prior serving revision is healthy before migration")
    assert 'SMOKE_RATE_LIMIT_CHECKS: "false"' in smoke
    assert "PREVIOUS_SHA: ${{ steps.build.outputs.previous_sha }}" in smoke
    assert "--profile production" in smoke
    assert '--expected-revision "$PREVIOUS_SHA"' in smoke
    assert "secrets.VERCEL_TOKEN" not in smoke
    assert preflight.index("vercel_release.py preflight") < preflight.index("deploy_smoke.py")
    assert "needs: preflight" in JOBS["migrate"]


def _strict_smoke_consumer(step, mode, sha_var):
    assert f'python3 -I -S - "${sha_var}" "$smoke_report" {mode} "$PRODUCTION_DOMAIN"' in step
    assert '--output-json "$smoke_report"' in step
    assert step.index('--output-json "$smoke_report"') < step.index("python3 -I -S -")
    source = step.split("<<'PY'\n", 1)[1].split("\n          PY", 1)[0]
    assert "for observation in 1 2; do" in step
    assert "https://$PRODUCTION_DOMAIN/health" in step
    assert f'test "$observed" = "${sha_var}"' in step
    assert step.index("PY\n          # Final independent") < step.index("https://$PRODUCTION_DOMAIN/health")
    return textwrap.dedent(source).strip()


def _smoke_consumers():
    return [
        _strict_smoke_consumer(
            _step(JOBS["preflight"], "Verify prior serving revision is healthy before migration"),
            "read-only",
            "PREVIOUS_SHA",
        ),
        _strict_smoke_consumer(_step(JOBS["release"], "Smoke the live site"), "strict", "GITHUB_SHA"),
        _strict_smoke_consumer(
            _step(JOBS["release"], "Roll back to the previous deployment"), "strict", "PREVIOUS_SHA"
        ),
    ]


def test_every_smoke_has_measurement_validation_and_fresh_exact_revision_checks():
    sources = _smoke_consumers()
    assert all(source == sources[0] for source in sources)
    assert "prior-smoke.json" in JOBS["preflight"]
    assert "candidate-smoke.json" in JOBS["release"]
    assert "rollback-smoke.json" in JOBS["release"]
    assert "actions/upload-artifact@" in JOBS["preflight"]
    assert "actions/upload-artifact@" in JOBS["release"]


@pytest.mark.parametrize(
    "mode,fault",
    [
        ("strict", None),
        ("read-only", None),
        ("strict", "missing-rate"),
        ("strict", "warning"),
        ("strict", "wrong-sha"),
        ("strict", "duplicate-check"),
        ("strict", "zero-attempts"),
        ("read-only", "missing-read"),
    ],
)
def test_embedded_smoke_evidence_validator_blocks_incomplete_green_reports(tmp_path, mode, fault):
    source = _smoke_consumers()[0]
    profile = json.loads((REPO_ROOT / ".qa/deploy-smoke.json").read_text(encoding="utf-8"))["profiles"]["production"]
    names = [check["name"] for check in profile["checks"]]
    if mode == "strict":
        names += [check["name"] for check in profile["rate_limit_checks"]]
    checks = [{"name": name, "passed": True, "attempts": 1, "failures": []} for name in names]
    report = {
        "verdict": "PASS",
        "profile": "production",
        "base_url": f"https://{DOMAIN}",
        "expected_revision": SHA,
        "served_revision": SHA,
        "revision_observations": [SHA, SHA],
        "summary": {"total": len(checks), "passed": len(checks), "failed": 0, "warnings": 0},
        "checks": checks,
    }
    if fault in {"missing-rate", "missing-read"}:
        checks.pop()
        report["summary"]["total"] -= 1
        report["summary"]["passed"] -= 1
    elif fault == "warning":
        checks[-1]["passed"] = False
        checks[-1]["blocking"] = False
        report["summary"]["passed"] -= 1
        report["summary"]["warnings"] = 1
    elif fault == "wrong-sha":
        report["served_revision"] = OLD_SHA
    elif fault == "duplicate-check":
        checks[-1] = checks[0]
    elif fault == "zero-attempts":
        checks[-1]["attempts"] = 0
    path = tmp_path / "smoke.json"
    path.write_text(json.dumps(report), encoding="utf-8")
    result = subprocess.run(
        [sys.executable, "-I", "-S", "-", SHA, str(path), mode, DOMAIN],
        input=source,
        text=True,
        capture_output=True,
        cwd=REPO_ROOT,
        env={},
        check=False,
        timeout=30,
    )
    assert (result.returncode == 0) == (fault is None), result.stdout + result.stderr
