"""CI pipeline gates: Postgres-only backend run, preview-build E2E, flaky tests
fail the build, and parallel jobs (gap review S14, N5).

Plain-text checks on ci.yml and playwright.config.ts (no PyYAML: CI's backend
job does not install it), plus the flaky-test scripts the checkpoint runs.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
CI = (REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
PLAYWRIGHT_CONFIG = (REPO_ROOT / "playwright.config.ts").read_text(encoding="utf-8")

if str(REPO_ROOT / "qa-engine") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "qa-engine"))
import flaky_tests  # noqa: E402
from quality_gate import PRESET_POLICIES, evaluate_policy_gate, parse_playwright_json  # noqa: E402
from tests.helpers.workflows import workflow_jobs as _jobs

# Job ids that branch protection requires or checkpoint reads; never rename.
EXPECTED_JOBS = {"backend", "regression-fast-lane", "frontend", "e2e", "security", "checkpoint"}


def _step(job_block: str, name: str) -> str:
    """Text of one step (from its `- name:` line to the next step)."""
    parts = re.split(r"^      - ", job_block, flags=re.M)
    matches = [p for p in parts if p.startswith(f"name: {name}\n")]
    assert len(matches) == 1, f"step '{name}' not found exactly once"
    return matches[0]


JOBS = _jobs(CI)


def test_ci_keeps_every_required_job():
    assert set(JOBS) == EXPECTED_JOBS


# --- REQUIRE_POSTGRES ---------------------------------------------------------


@pytest.mark.parametrize(
    "job, step",
    [("backend", "Run Pytest test suite with JUnit XML"), ("regression-fast-lane", "Run affected tests")],
)
def test_postgres_pytest_steps_fail_on_any_skip(job, step):
    text = _step(JOBS[job], step)
    assert 'REQUIRE_POSTGRES: "1"' in text
    assert "DATABASE_URL: postgresql+psycopg://" in text


def test_sqlite_governance_step_does_not_require_postgres():
    """The pre-migration governance unit tests run on SQLite by design."""
    text = _step(JOBS["backend"], "Run governance control unit tests")
    assert "REQUIRE_POSTGRES" not in text and "DATABASE_URL" not in text


# --- E2E against the production build -------------------------------------------


def test_e2e_runs_against_vite_preview_build():
    run = _step(JOBS["e2e"], "Run Playwright E2E Suite")
    assert "PW_FRONTEND: preview" in run
    # Playwright's webServer builds the bundle before serving it with preview.
    assert '"npm run build --prefix frontend && npm run preview --prefix frontend' in PLAYWRIGHT_CONFIG
    # Frontend dependencies are installed before the suite builds the bundle.
    e2e = JOBS["e2e"]
    assert e2e.index("name: Install frontend dependencies") < e2e.index("name: Run Playwright E2E Suite")


# --- S14: a test that only passes on retry fails CI ---------------------------------


def test_playwright_step_fails_on_flaky_tests():
    run = _step(JOBS["e2e"], "Run Playwright E2E Suite")
    assert "npm run test:e2e -- --fail-on-flaky-tests" in run


def test_playwright_retries_once_in_ci_for_trace_capture():
    assert "retries: process.env.CI ? 1 : 0," in PLAYWRIGHT_CONFIG
    assert 'trace: "on-first-retry"' in PLAYWRIGHT_CONFIG


def test_checkpoint_blocks_flaky_tests_with_zero_tolerance():
    block = _step(JOBS["checkpoint"], "Block flaky tests on this revision")
    assert "flaky_tests.py check" in block and "--max-flaky 0" in block
    assert "|| true" not in block


def _retry_pass_report(tmp_path: Path) -> Path:
    report = {
        "stats": {"expected": 1, "unexpected": 0, "flaky": 1, "skipped": 0},
        "suites": [
            {
                "title": "booking.spec.ts",
                "file": "booking.spec.ts",
                "specs": [
                    {"title": "passes only on retry", "tests": [{"projectName": "chromium", "status": "flaky"}]},
                    {"title": "stable", "tests": [{"projectName": "chromium", "status": "expected"}]},
                ],
            }
        ],
    }
    path = tmp_path / "playwright-report.json"
    path.write_text(json.dumps(report), encoding="utf-8")
    return path


def test_e2e_quality_gate_fails_on_a_retry_pass(tmp_path):
    gate_input = parse_playwright_json(str(_retry_pass_report(tmp_path)))
    result = evaluate_policy_gate(gate_input, PRESET_POLICIES["PRODUCTION_STRICT"])
    assert result.passed is False
    assert any("flaky" in v for v in result.violations)


def test_checkpoint_check_fails_on_a_single_run_retry_pass(tmp_path, capsys):
    history = tmp_path / "history.json"
    assert (
        flaky_tests.main(
            [
                "record",
                "--history",
                str(history),
                "--playwright-json",
                str(_retry_pass_report(tmp_path)),
                "--revision",
                "abc123",
                "--run-id",
                "1",
                "--attempt",
                "1",
            ]
        )
        == 0
    )
    assert flaky_tests.main(["check", "--history", str(history), "--revision", "abc123", "--max-flaky", "0"]) == 1
    assert "passes only on retry" in capsys.readouterr().out


# --- N5: jobs run in parallel -------------------------------------------------------


def test_only_checkpoint_waits_for_other_jobs():
    waiting = {job for job, block in JOBS.items() if re.search(r"^    needs:", block, re.M)}
    assert waiting == {"checkpoint"}
    for job, block in JOBS.items():
        if job != "checkpoint":
            assert "needs." not in block, f"job '{job}' reads needs.* but has no needs:"


def test_checkpoint_still_waits_for_every_gated_job():
    needs = re.search(r"^    needs: \[(.*)\]$", JOBS["checkpoint"], re.M)
    assert needs and {n.strip() for n in needs.group(1).split(",")} == EXPECTED_JOBS - {"checkpoint"}
    assert "if: ${{ always() }}" in JOBS["checkpoint"]


def test_browser_gate_runs_for_release_candidate_and_premerge():
    browser = (REPO_ROOT / ".github/workflows/nightly-cross-browser.yml").read_text(encoding="utf-8")
    trigger = browser.split("\non:\n", 1)[1].split("\npermissions:", 1)[0]
    assert "push:\n    branches: [main]" in trigger
    assert "pull_request:\n    branches: [main]" in trigger
    assert "--fail-on-flaky-tests" in browser
    assert "--policy PRODUCTION_STRICT" in browser
    assert "PW_FRONTEND: preview" in browser
    for project in ("firefox", "webkit", "mobile-chrome", "mobile-safari"):
        assert f"project: {project}" in browser


def test_candidate_ci_has_no_repository_secret_references():
    """Same-repo draft PRs execute candidate code; ephemeral CI has no need for secrets."""
    active = "\n".join(line for line in CI.splitlines() if not line.lstrip().startswith("#"))
    assert not re.search(r"\bsecrets\s*(?:\.|\[)", active), "CI must not expose repository secrets to candidate code"


@pytest.mark.parametrize("job", ["backend", "regression-fast-lane", "e2e"])
def test_ephemeral_postgres_service_and_clients_share_throwaway_credentials(job):
    block = JOBS[job]
    password = "${{ format('ci-{0}-{1}', github.run_id, github.run_attempt) }}"
    assert re.findall(r"^\s+POSTGRES_USER: (.+)$", block, re.M) == ["qa_ci"]
    assert re.findall(r"^\s+POSTGRES_DB: (.+)$", block, re.M) == ["qa_intelligence"]
    assert re.findall(r"^\s+POSTGRES_PASSWORD: (.+)$", block, re.M) == [password]
    urls = re.findall(r"^\s+DATABASE_URL: (.+)$", block, re.M)
    expected = f"postgresql+psycopg://qa_ci:{password}@localhost:5432/qa_intelligence"
    assert urls == [expected, expected]


def test_all_ci_postgres_services_and_client_urls_are_covered():
    """A future added service or client must explicitly join the isolation checks."""
    assert {name for name, block in JOBS.items() if re.search(r"^\s+postgres:", block, re.M)} == {
        "backend",
        "regression-fast-lane",
        "e2e",
    }
    assert {name for name, block in JOBS.items() if re.search(r"^\s+DATABASE_URL:", block, re.M)} == {
        "backend",
        "regression-fast-lane",
        "e2e",
    }


@pytest.mark.parametrize(
    "job,runner,report,events,artifact",
    [
        ("backend", "pytest", "pytest-report.xml", "pytest-case-evidence.jsonl", "ci-evidence-backend"),
        ("frontend", "vitest", "vitest-report.xml", "vitest-case-evidence.json", "ci-evidence-vitest"),
        ("e2e", "playwright", "playwright-report.json", "playwright-step-evidence.json", "ci-evidence-e2e"),
    ],
)
def test_case_evidence_requires_same_native_run_and_independent_checkpoint(job, runner, report, events, artifact):
    producer = _step(JOBS[job], f"Build {runner} per-case evidence manifest")
    consumer = _step(
        JOBS["checkpoint"], "Verify every primary runner case against its report and native execution identity"
    )
    assert f"per_case_evidence.py build --runner {runner}" in producer
    verify = consumer.split(f"per_case_evidence.py verify --runner {runner}", 1)[1].split("python qa-engine/", 1)[0]
    for block in (producer, verify):
        for token in (
            report,
            events,
            "case-evidence-manifest.json",
            '--revision "$GITHUB_SHA"',
            '--run-id "$GITHUB_RUN_ID"',
            '--run-attempt "$GITHUB_RUN_ATTEMPT"',
            f"--job {job}",
        ):
            assert token in block
        assert "|| true" not in block and "continue-on-error" not in block
    assert f"name: {artifact}" in JOBS[job]
    assert f"name: {artifact}" in JOBS["checkpoint"]
    assert "if: ${{ !cancelled() }}" in producer and "if: ${{ !cancelled() }}" in consumer


def test_snapshot_receives_all_runner_reports_events_and_run_attempt():
    snapshot = _step(JOBS["checkpoint"], "Build Test Explorer snapshot")
    for flag in ("--vitest-junit-xml", "--pytest-events", "--playwright-events", "--vitest-events", "--run-attempt"):
        assert flag in snapshot
    assert "if: ${{ !cancelled() }}" in snapshot
    assert "if: ${{ !cancelled() }}" in _step(JOBS["checkpoint"], "Upload Test Explorer snapshot")


def test_native_ci_runs_actual_evidence_collectors():
    pytest_step = _step(JOBS["backend"], "Run Pytest test suite with JUnit XML")
    assert "-p pytest_evidence_plugin -o enable_assertion_pass_hook=true" in pytest_step
    assert "--case-evidence=test-results/pytest-case-evidence.jsonl" in pytest_step
    vitest_step = _step(JOBS["frontend"], "Unit test frontend with coverage floor")
    assert "npm run test:coverage" in vitest_step
    assert "--includeTaskLocation" in vitest_step
    assert "--reporter=junit" in vitest_step
    assert "--reporter=./src/test/case-evidence-reporter.mjs" in vitest_step
    assert "--outputFile.junit=test-results/vitest-report.xml" in vitest_step
    assert "stepEvidenceReporter.ts" in PLAYWRIGHT_CONFIG


def test_matrix_evidence_manifest_binds_browser_project_and_attempt():
    browser = (REPO_ROOT / ".github/workflows/nightly-cross-browser.yml").read_text(encoding="utf-8")
    step = _step(_jobs(browser)["e2e"], "Build matrix per-case evidence manifest")
    assert "BROWSER_PROJECT: ${{ matrix.project }}" in step
    assert '--project "$BROWSER_PROJECT"' in step
    assert '--run-attempt "$GITHUB_RUN_ATTEMPT"' in step
    assert "--job e2e" in step
    assert "|| true" not in step and "continue-on-error" not in step


def test_publication_is_trusted_green_main_and_attempt_bound():
    publish = (REPO_ROOT / ".github/workflows/publish-test-evidence.yml").read_text(encoding="utf-8")
    jobs = _jobs(publish)
    assert "branch=main&event=push&status=success" in jobs["build"]
    assert "source.workflow_run_id" in jobs["build"] and "source.run_attempt // 1" in jobs["build"]
    assert "source.workflow_run_id" in jobs["publish"] and "source.run_attempt // 1" in jobs["publish"]
    assert "failed_tests" in jobs["build"] and "failed_tests" in jobs["publish"]
    assert "ARCHIVE[@]:3" in jobs["publish"]
    assert 'grep -v -Fx -e "$SIDECAR"' in jobs["publish"]
