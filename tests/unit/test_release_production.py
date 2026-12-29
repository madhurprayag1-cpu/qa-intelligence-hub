"""The automatic production release: scripts/vercel_release.py and its workflow.

No network: every Vercel API call goes through a fake.
"""

import importlib.util
import re
import sys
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


class FakeVercel:
    def __init__(self, *polls, serving=(200, {"id": OLD, "meta": {"githubCommitSha": OLD_SHA}}), promote=201):
        self.polls, self.serving, self.promote = list(polls), serving, promote
        self.calls = []

    def __call__(self, method, url, token):
        assert token == TOKEN and "teamId=team_x" in url
        path = url.split("api.vercel.com", 1)[1].split("?")[0]
        self.calls.append((method, path))
        if path == "/v7/deployments":
            return 200, {"deployments": self.polls.pop(0) if len(self.polls) > 1 else self.polls[0]}
        return (self.promote, None) if method == "POST" else self.serving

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
    fake = FakeVercel([_build()], serving=(200, {"id": NEW, "meta": {"githubCommitSha": SHA}}))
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


def test_rollback_promotes_the_recorded_deployment(run):
    fake = FakeVercel([])
    assert run(fake, "rollback", "--to", OLD)[0] == 0
    assert fake.promoted == [OLD]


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
