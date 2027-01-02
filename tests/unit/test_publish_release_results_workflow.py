"""publish-release-results.yml and the release wait step: who may write, and what is checked."""

import re
from pathlib import Path

import pytest
from tests.helpers.workflows import workflow_jobs

ROOT = Path(__file__).resolve().parents[2]
TEXT = (ROOT / ".github" / "workflows" / "publish-release-results.yml").read_text(encoding="utf-8")
JOBS = workflow_jobs(TEXT)
RELEASE = (ROOT / ".github" / "workflows" / "release-production.yml").read_text(encoding="utf-8")


@pytest.mark.requirement("REQ-RESULTS-005")
def test_only_successful_same_repository_main_push_ci_runs_start_it():
    head = TEXT.split("\npermissions:", 1)[0]
    assert "workflow_run:\n    workflows: [CI]\n    types: [completed]\n    branches: [main]" in head
    assert "pull_request" not in head
    condition = JOBS["verify"].split("    runs-on:", 1)[0]
    for clause in (
        "conclusion == 'success'",
        "event == 'push'",
        "head_branch == 'main'",
        "head_repository.full_name == github.repository",
    ):
        assert clause in condition
    assert '[ "$WORKFLOW_PATH" = ".github/workflows/ci.yml" ]' in JOBS["verify"]


@pytest.mark.requirement("REQ-RESULTS-005")
def test_only_the_publish_job_can_write_and_only_to_contents():
    assert "\npermissions: {}\n" in TEXT
    assert "contents: write" not in JOBS["verify"] and "contents: read" in JOBS["verify"]
    assert "contents: write" in JOBS["publish"]
    assert len(re.findall(r"\b[a-z-]+: write\b", TEXT)) == 1
    assert "    needs: verify\n" in JOBS["publish"]


@pytest.mark.requirement("REQ-RESULTS-005")
def test_no_package_is_installed_and_no_candidate_code_runs():
    for forbidden in ("pip install", "npm ci", "npm install", "setup-python", "setup-node", "pull_request_target"):
        assert forbidden not in TEXT
    # Every checkout is of main, never of the run's commit.
    assert TEXT.count("ref: main") == 2 and "head_sha" not in TEXT.replace("\\(.head_sha)", "")
    assert "release_results.py verify" in JOBS["verify"] and "release_results.py verify" in JOBS["publish"]


@pytest.mark.requirement("REQ-RESULTS-005")
def test_the_data_branch_is_never_force_pushed_and_never_main():
    assert not re.search(r"git push[^\n]*(--force|--mirror| -f\b| \+)", TEXT)
    assert 'git push origin "data:refs/heads/$DATA_BRANCH"' in JOBS["publish"]
    assert "DATA_BRANCH: test-results-data" in TEXT
    assert "refs/heads/main" not in TEXT


@pytest.mark.requirement("REQ-RESULTS-006")
def test_the_release_waits_and_only_an_absent_file_may_pass_with_a_warning():
    gate = RELEASE.split("\n  preflight:", 1)[0]
    step = gate.split("- name: Check published test results for this exact commit", 1)[1]
    assert "steps.tip.outputs.current == 'true'" in step
    assert "results/$GITHUB_SHA.json.gz.b64?ref=test-results-data" in step and "seq 30" in step
    # A present file is always validated, and a set-but-invalid one stops the release (no `|| true`).
    assert '--sha "$GITHUB_SHA" --require-no-failures' in step and "|| true" not in step
    # Absent after the wait: a warning by default, an error only when the owner made it required.
    assert '[ "$REQUIRED" = "true" ]' in step and step.index("::error") < step.index("::warning")
    # The variable "false" skips only this step, never the CI or semantic checks.
    assert "vars.RESULTS_PUBLISH_REQUIRED != 'false'" in step
    assert "scripts/check_sha_green.py" in gate and "check_semantic_release.py" in gate
    assert "timeout-minutes: 90" in gate
