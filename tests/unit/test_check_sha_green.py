"""Unit tests for scripts/check_sha_green.py (promotion gate: green CI on the exact SHA).

No network: every GitHub API call goes through a fake ``get``.
"""

import importlib.util
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
_SPEC = importlib.util.spec_from_file_location("check_sha_green", REPO_ROOT / "scripts" / "check_sha_green.py")
gate = importlib.util.module_from_spec(_SPEC)
sys.modules["check_sha_green"] = gate  # dataclasses resolve annotations through sys.modules
_SPEC.loader.exec_module(gate)

SHA = "0123456789abcdef0123456789abcdef01234567"
REPO = "madhurprayag1-cpu/qa-intelligence-hub"
ENV = {"GITHUB_TOKEN": "test-token-not-real"}


def _run(name, conclusion="success", status="completed", run_id=1, app="github-actions"):
    workflow_run = 9000 if name.startswith("E2E (") else run_id
    return {
        "id": run_id,
        "name": name,
        "status": status,
        "conclusion": conclusion,
        "started_at": f"2026-12-14T10:00:{run_id % 60:02d}Z",
        "app": {"slug": app, "id": 15368},
        "head_sha": SHA,
        "completed_at": datetime.now(timezone.utc).isoformat(),
        "details_url": f"https://github.com/{REPO}/actions/runs/{workflow_run}/job/{run_id}",
    }


def _all_green(start_id=1):
    return [_run(name, run_id=start_id + i) for i, name in enumerate(gate.REQUIRED_CHECKS)]


class FakeGitHub:
    """Serves check-run pages; records every URL and header set it was called with."""

    def __init__(self, runs, status=200, page_size=None, body=None):
        self.runs, self.status, self.body = runs, status, body
        self.page_size = page_size or gate.PER_PAGE
        self.calls = []

    def __call__(self, url, headers):
        self.calls.append((url, headers))
        if self.body is not None or self.status != 200:
            return self.status, self.body
        if "/actions/runs/" in url:
            run_id = int(url.rsplit("/", 1)[1])
            name = "E2E (firefox)" if run_id == 9000 else next(r["name"] for r in self.runs if r["id"] == run_id)
            return 200, {
                "path": ".github/workflows/" + gate.CHECK_WORKFLOWS[name],
                "head_sha": SHA,
                "head_branch": "main",
                "repository": {"full_name": REPO},
            }
        page = int(re.search(r"[?&]page=(\d+)", url).group(1))
        chunk = self.runs[(page - 1) * self.page_size : page * self.page_size]
        return 200, {"total_count": len(self.runs), "check_runs": chunk}


def _main(fake, *extra, env=ENV):
    return gate.main(["--repo", REPO, "--sha", SHA, *extra], get=fake, environ=env)


def test_all_required_checks_green_exits_0(capsys):
    fake = FakeGitHub(_all_green())
    assert _main(fake) == 0
    out = capsys.readouterr().out
    assert out.startswith(f"GREEN: required checks on {SHA}")
    for name in gate.REQUIRED_CHECKS:
        assert f"[ok] {name}: completed/success" in out


def test_request_targets_exact_sha_with_token_and_all_filter():
    fake = FakeGitHub(_all_green())
    _main(fake)
    url, headers = fake.calls[0]
    assert url == (f"https://api.github.com/repos/{REPO}/commits/{SHA}/check-runs?filter=all&per_page=100&page=1")
    assert headers["Authorization"] == "Bearer test-token-not-real"
    assert headers["Accept"] == "application/vnd.github+json"


@pytest.mark.parametrize(
    "conclusion, status",
    [
        ("failure", "completed"),
        ("cancelled", "completed"),
        ("skipped", "completed"),
        ("neutral", "completed"),
        ("timed_out", "completed"),
        (None, "in_progress"),
        (None, "queued"),
    ],
)
def test_any_required_check_not_successful_exits_1(capsys, conclusion, status):
    runs = _all_green()
    runs[2] = _run("e2e", conclusion=conclusion, status=status, run_id=runs[2]["id"])
    assert _main(FakeGitHub(runs)) == 1
    out = capsys.readouterr().out
    assert out.startswith("NOT GREEN") and "[BLOCK] e2e" in out


@pytest.mark.parametrize("missing", gate.REQUIRED_CHECKS)
def test_missing_required_check_exits_1(capsys, missing):
    runs = [r for r in _all_green() if r["name"] != missing]
    assert _main(FakeGitHub(runs)) == 1
    assert f"[BLOCK] {missing}: missing" in capsys.readouterr().out


def test_no_check_runs_at_all_exits_1():
    assert _main(FakeGitHub([])) == 1


def test_check_run_from_another_app_does_not_count(capsys):
    runs = [r for r in _all_green() if r["name"] != "backend"] + [_run("backend", run_id=99, app="evil-app")]
    assert _main(FakeGitHub(runs)) == 1
    assert "[BLOCK] backend: missing" in capsys.readouterr().out


def test_newest_run_decides_failed_rerun_blocks(capsys):
    runs = _all_green() + [_run("checkpoint", conclusion="failure", run_id=500)]
    assert _main(FakeGitHub(runs)) == 1
    assert "[BLOCK] checkpoint: completed/failure" in capsys.readouterr().out


def test_newest_run_decides_successful_rerun_passes():
    runs = _all_green(start_id=100) + [_run("frontend", conclusion="failure", run_id=5)]
    assert _main(FakeGitHub(runs)) == 0


def test_queued_rerun_without_start_time_blocks():
    rerun = _run("backend", conclusion=None, status="queued", run_id=900)
    rerun["started_at"] = None
    assert _main(FakeGitHub(_all_green() + [rerun])) == 1


def test_pagination_reads_every_page(monkeypatch):
    monkeypatch.setattr(gate, "PER_PAGE", 3)
    noise = [_run(f"other-{i}", run_id=1000 + i) for i in range(5)]
    fake = FakeGitHub(noise + _all_green(), page_size=3)
    assert _main(fake) == 0
    pages = [call for call in fake.calls if "/check-runs?" in call[0]]
    assert len(pages) == (len(noise + _all_green()) + 2) // 3


def test_require_flag_replaces_default_list(capsys):
    assert _main(FakeGitHub([_run("backend")]), "--require", "backend") == 0
    assert "e2e" not in capsys.readouterr().out


@pytest.mark.parametrize("sha", ["main", "0123456", SHA[:39], SHA + "0", "g" * 40, ""])
def test_rejects_anything_but_a_full_sha_with_exit_2(capsys, sha):
    fake = FakeGitHub(_all_green())
    assert gate.main(["--repo", REPO, "--sha", sha], get=fake, environ=ENV) == 2
    assert "full 40-character commit SHA" in capsys.readouterr().err
    assert fake.calls == []


def test_uppercase_sha_is_normalised():
    fake = FakeGitHub(_all_green())
    assert gate.main(["--repo", REPO, "--sha", SHA.upper()], get=fake, environ=ENV) == 0
    assert f"/commits/{SHA}/" in fake.calls[0][0]


@pytest.mark.parametrize("repo", ["", "no-slash", "a/b/c", "a/b?x=1"])
def test_rejects_bad_repo_with_exit_2(repo):
    fake = FakeGitHub(_all_green())
    assert gate.main(["--repo", repo, "--sha", SHA], get=fake, environ=ENV) == 2
    assert fake.calls == []


def test_repo_defaults_to_github_repository_env():
    fake = FakeGitHub(_all_green())
    assert gate.main(["--sha", SHA], get=fake, environ={**ENV, "GITHUB_REPOSITORY": REPO}) == 0


def test_gh_token_is_accepted():
    assert _main(FakeGitHub(_all_green()), env={"GH_TOKEN": "x"}) == 0


def test_missing_token_exits_2_without_calling_api(capsys):
    fake = FakeGitHub(_all_green())
    assert _main(fake, env={}) == 2
    assert "GITHUB_TOKEN" in capsys.readouterr().err and fake.calls == []


@pytest.mark.parametrize("api_url", ["http://api.github.com", "https://api.github.com?x=1", "file:///etc"])
def test_rejects_non_https_api_url(api_url):
    fake = FakeGitHub(_all_green())
    assert _main(fake, "--api-url", api_url) == 2 and fake.calls == []


@pytest.mark.parametrize(
    "status, body",
    [
        (404, {"message": "Not Found"}),
        (401, {"message": "Bad credentials"}),
        (500, None),
        (200, ["not", "a", "dict"]),
        (200, {"total_count": 1}),
    ],
)
def test_api_errors_exit_2_and_never_print_token(capsys, status, body):
    fake = FakeGitHub([], status=status, body=body)
    assert _main(fake) == 2
    captured = capsys.readouterr()
    assert "check-sha-green:" in captured.err
    assert "test-token-not-real" not in captured.err + captured.out


def test_network_error_exits_2(capsys):
    def broken(url, headers):
        raise gate.GateInputError("GitHub API request failed: URLError: offline")

    assert _main(broken) == 2
    assert "offline" in capsys.readouterr().err


def test_too_many_pages_is_an_error():
    fake = FakeGitHub([_run(f"x{i}", run_id=i) for i in range(gate.PER_PAGE * gate.MAX_PAGES + 1)])
    assert _main(fake) == 2


# --- the constant list stays in sync with the workflows that define the checks -------------


def _job_block(workflow: str, job: str) -> str:
    text = (REPO_ROOT / ".github" / "workflows" / workflow).read_text(encoding="utf-8")
    match = re.search(rf"^  {re.escape(job)}:\n((?:    .*\n|\s*\n)+)", text, re.MULTILINE)
    assert match, f"job {job!r} not found in {workflow}"
    return match.group(1)


@pytest.mark.parametrize("job", ["backend", "frontend", "e2e", "checkpoint"])
def test_ci_jobs_exist_and_keep_their_id_as_check_name(job):
    assert job in gate.REQUIRED_CHECKS
    # A `name:` directly under the job would rename its check run.
    assert not re.search(r"^    name:", _job_block("ci.yml", job), re.MULTILINE)


def test_sbom_matrix_matches_required_check_names():
    block = _job_block("supply-chain.yml", "sbom-and-scan")
    assert not re.search(r"^    name:", block, re.MULTILINE)
    images = re.search(r"^        image: \[([^\]]*)\]", block, re.MULTILINE)
    assert images, "sbom-and-scan matrix.image list not found"
    names = {f"sbom-and-scan ({image.strip()})" for image in images.group(1).split(",")}
    assert names == {n for n in gate.REQUIRED_CHECKS if n.startswith("sbom-and-scan")}


def test_required_list_is_exactly_the_documented_set():
    assert set(gate.REQUIRED_CHECKS) == {
        "backend",
        "frontend",
        "e2e",
        "checkpoint",
        "sbom-and-scan (backend)",
        "sbom-and-scan (frontend)",
        "security",
        "regression-fast-lane",
        "workflow-lint",
        "catalog",
        "ruff",
        "mypy",
        "Analyze (python)",
        "Analyze (javascript-typescript)",
        "E2E (firefox)",
        "E2E (webkit)",
        "E2E (mobile-chrome)",
        "E2E (mobile-safari)",
    }


class FakeStagingGitHub(FakeGitHub):
    """Trusted metadata/job endpoint fixtures; no real staging activity."""

    def __init__(self, runs, *, workflow=None, job=None):
        super().__init__(runs)
        self.workflow = workflow or {}
        self.job = job or {}

    def __call__(self, url, headers):
        if "/actions/jobs/" in url:
            self.calls.append((url, headers))
            return 200, {
                "id": 2000,
                "run_id": 2000,
                "head_sha": SHA,
                "name": "Staging release rehearsal",
                "status": "completed",
                "conclusion": "success",
                "steps": [
                    {"name": name, "status": "completed", "conclusion": "success"}
                    for name in gate.STAGING_REQUIRED_STEPS
                ],
                **self.job,
            }
        if url.endswith("/actions/runs/2000"):
            self.calls.append((url, headers))
            return 200, {
                "id": 2000,
                "name": "Release Rehearsal",
                "path": ".github/workflows/rehearse-release.yml",
                "head_sha": SHA,
                "head_branch": "main",
                "repository": {"full_name": REPO},
                "event": "workflow_dispatch",
                "status": "completed",
                "conclusion": "success",
                **self.workflow,
            }
        return super().__call__(url, headers)


def test_required_staging_blocks_missing_and_mock_only(tmp_path):
    manifest = tmp_path / "manifest.json"
    runs = _all_green() + [_run("mock-rehearsal", run_id=2000)]
    assert _main(FakeStagingGitHub(runs), "--require-staging", "--manifest", str(manifest)) == 1
    import json

    data = json.loads(manifest.read_text())
    assert data["verdict"] == "NO_GO"
    assert set(data["checks"]) == set(gate.REQUIRED_CHECKS)


def test_required_staging_accepts_only_complete_provenance_fixture(tmp_path):
    runs = _all_green() + [_run("Staging release rehearsal", run_id=2000)]
    assert _main(FakeStagingGitHub(runs), "--require-staging", "--manifest", str(tmp_path / "manifest")) == 0


@pytest.mark.parametrize(
    "workflow, job",
    [
        ({"path": ".github/workflows/ci.yml"}, {}),
        ({"head_branch": "feature"}, {}),
        ({"head_sha": "f" * 40}, {}),
        ({"event": "pull_request"}, {}),
        ({"conclusion": "failure"}, {}),
        ({}, {"run_id": 3000}),
        ({}, {"head_sha": "f" * 40}),
        ({}, {"conclusion": "skipped"}),
        ({}, {"steps": []}),
        ({}, {"steps": [{"name": "mock-rehearsal", "status": "completed", "conclusion": "success"}]}),
    ],
)
def test_required_staging_blocks_bad_provenance_or_missing_actual_steps(workflow, job):
    runs = _all_green() + [_run("Staging release rehearsal", run_id=2000)]
    assert _main(FakeStagingGitHub(runs, workflow=workflow, job=job), "--require-staging") == 1


def test_required_staging_latest_pending_blocks():
    runs = _all_green() + [_run("Staging release rehearsal", run_id=2000)]
    runs.append(_run("Staging release rehearsal", run_id=3000, status="queued", conclusion=None))
    assert _main(FakeStagingGitHub(runs), "--require-staging") == 1


def test_staging_override_cannot_replace_complete_gate():
    assert _main(FakeGitHub(_all_green()), "--require", "backend", "--require-staging") == 2


def test_required_staging_stale_or_skipped_blocks():
    from datetime import timedelta

    staged = _run("Staging release rehearsal", run_id=2000)
    staged["completed_at"] = (datetime.now(timezone.utc) - timedelta(hours=25)).isoformat()
    assert _main(FakeStagingGitHub(_all_green() + [staged]), "--require-staging") == 1
    staged["completed_at"] = datetime.now(timezone.utc).isoformat()
    steps = [{"name": name, "status": "completed", "conclusion": "success"} for name in gate.STAGING_REQUIRED_STEPS]
    steps[3]["conclusion"] = "skipped"
    assert _main(FakeStagingGitHub(_all_green() + [staged], job={"steps": steps}), "--require-staging") == 1
