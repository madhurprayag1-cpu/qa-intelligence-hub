"""CI and supply-chain hygiene checks (roadmap P2-15, gap review S16).

Plain-text checks on the workflow files, vercel.json and the requirements
files. No PyYAML: CI's backend job does not install it.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS = REPO_ROOT / ".github" / "workflows"
CI = (WORKFLOWS / "ci.yml").read_text(encoding="utf-8")


def _requirement_lines(path: Path) -> list[str]:
    return [
        line.strip()
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]


def _jobs(workflow_text: str) -> dict[str, str]:
    """Map each job id to its block of text (jobs are 2-space keys under jobs:)."""
    body = workflow_text.split("\njobs:\n", 1)[1]
    jobs: dict[str, str] = {}
    current = None
    for line in body.splitlines():
        match = re.match(r"^  ([A-Za-z0-9_-]+):\s*$", line)
        if match:
            current = match.group(1)
            jobs[current] = ""
        elif current is not None:
            jobs[current] += line + "\n"
    return jobs


# --- requirements -----------------------------------------------------------


def test_root_requirements_mirror_backend_runtime_requirements():
    """Vercel reads the root file, Render/Docker/CI the backend one: no drift."""
    assert _requirement_lines(REPO_ROOT / "requirements.txt") == _requirement_lines(
        REPO_ROOT / "backend" / "requirements.txt"
    )


@pytest.mark.parametrize(
    "name",
    [
        "requirements.txt",
        "backend/requirements.txt",
        "backend/requirements-dev.txt",
        "backend/requirements-security.txt",
    ],
)
def test_every_requirement_is_pinned_exactly(name):
    for line in _requirement_lines(REPO_ROOT / name):
        if line.startswith("-r "):
            continue
        assert re.fullmatch(r"[A-Za-z0-9_.\-]+(\[[^\]]+\])?==[^\s=<>~!,]+", line), (
            f"{name}: '{line}' is not pinned with =="
        )


def test_test_only_tools_are_not_runtime_dependencies():
    runtime = {line.split("==")[0].lower() for line in _requirement_lines(REPO_ROOT / "backend" / "requirements.txt")}
    assert "pytest-cov" not in runtime
    dev = _requirement_lines(REPO_ROOT / "backend" / "requirements-dev.txt")
    assert "-r requirements.txt" in dev
    assert any(line.startswith("pytest-cov==") for line in dev)


# --- ci.yml -------------------------------------------------------------------


def test_ci_has_read_only_top_level_permissions():
    assert re.search(r"^permissions:\n  contents: read\n", CI, re.M)


def test_ci_cancels_only_superseded_pull_request_runs():
    block = re.search(r"^concurrency:\n((?:  .*\n)+)", CI, re.M)
    assert block, "ci.yml needs a top-level concurrency block"
    text = block.group(1)
    assert "cancel-in-progress: ${{ github.event_name == 'pull_request' }}" in text
    # Non-PR runs (main pushes) get a unique group, so they are never cancelled.
    assert "github.run_id" in text


@pytest.mark.parametrize(
    "workflow",
    [
        "ci.yml",
        "supply-chain.yml",
        "uptime-probe.yml",
        "slack-alert.yml",
        "migrate-production.yml",
        "branch-cleanup.yml",
    ],
)
def test_every_job_has_a_timeout(workflow):
    text = (WORKFLOWS / workflow).read_text(encoding="utf-8")
    for job, block in _jobs(text).items():
        if re.search(r"^    uses: ", block, re.M):
            continue  # reusable-workflow call; the called job sets its own timeout
        match = re.search(r"^    timeout-minutes: (\d+)$", block, re.M)
        assert match, f"{workflow}: job '{job}' has no timeout-minutes"
        assert int(match.group(1)) <= 30, f"{workflow}: job '{job}' timeout above 30 minutes"


def test_ci_runs_frontend_coverage_floor():
    assert "npm run test:coverage" in _jobs(CI)["frontend"]


def test_ci_security_tools_are_pinned_not_upgraded():
    security = _jobs(CI)["security"]
    assert "--upgrade" not in security
    assert "pip install -r backend/requirements-security.txt" in security
    pins = {line.split("==")[0] for line in _requirement_lines(REPO_ROOT / "backend" / "requirements-security.txt")}
    assert {"bandit", "pip-audit", "pip-licenses"} <= pins


def _step_names(workflow_text: str) -> list[str]:
    return re.findall(r"^      - name: (.+)$", workflow_text, re.M)


def test_ci_has_no_step_that_claims_to_be_dast():
    """M5: ci.yml's security_scanner.py step sends no HTTP request; it only
    regex-matches fixed payload strings. The real DAST is dast-zap.yml."""
    names = _step_names(CI)
    claims = [n for n in names if re.search(r"\bdast\b", n, re.I) and "not DAST" not in n]
    assert not claims, claims
    step = CI.split("python qa-engine/security_scanner.py --mode gate", 1)[0].rsplit("- name: ", 1)[1]
    assert step.startswith("Payload pattern check (not DAST"), step
    assert "dast-zap.yml" in step
    # The release gate still reads the scanner's report.
    assert "--security-json test-results/security-dast-report.json" in CI
    zap = (WORKFLOWS / "dast-zap.yml").read_text(encoding="utf-8")
    assert "zaproxy/action-api-scan@" in zap
    assert "Run Automated DAST Security Scan" not in zap


def test_ci_checks_runtime_dependency_licences():
    security = _jobs(CI)["security"]
    assert "pip-licenses --python" in security
    assert "Frontend runtime dependency licence check" in security


# --- supply-chain.yml / alerts ------------------------------------------------


def test_grype_gate_fails_on_fixable_high():
    text = (WORKFLOWS / "supply-chain.yml").read_text(encoding="utf-8")
    gate = text.split("Gate on fixable Critical and High vulnerabilities", 1)[1].split("- name:", 1)[0]
    assert 'severity == "High" and .vulnerability.fix.state == "fixed"' in gate
    assert "exit 1" in gate


def test_uptime_probe_uses_shared_alert_with_summary():
    text = (WORKFLOWS / "uptime-probe.yml").read_text(encoding="utf-8")
    alert = _jobs(text)["alert"]
    assert "uses: ./.github/workflows/slack-alert.yml" in alert
    assert "summary: ${{ needs.probe.outputs.summary }}" in alert
    assert "qa_alert.py" not in alert


def test_slack_alert_summary_input_is_optional():
    text = (WORKFLOWS / "slack-alert.yml").read_text(encoding="utf-8")
    block = text.split("      summary:\n", 1)[1].split("\n      revision:", 1)[0]
    assert "required: false" in block and 'default: ""' in block
    # Text reaches the script through env, never interpolated into run:.
    assert "SUMMARY_TEXT: ${{ inputs.summary }}" in text
    run = text.split("run: |", 1)[1]
    assert "${{" not in run


# --- vercel.json ----------------------------------------------------------------

VERCEL = json.loads((REPO_ROOT / "vercel.json").read_text(encoding="utf-8"))


def test_vercel_build_uses_npm_ci():
    build = VERCEL["buildCommand"]
    assert "npm ci" in build
    assert "npm install" not in build


def test_vercel_function_bundles_qa_data_and_catalog():
    include = VERCEL["functions"]["api/index.py"]["includeFiles"]
    for folder in (".qa", "tests/catalog"):
        assert folder in include


def test_evidence_publish_pr_regenerates_the_catalog():
    """P2-2: catalog statuses are computed from .qa/evidence and a new snapshot
    adds parametrized cases, so an evidence-only PR would fail evidence-check.yml.
    The publish workflow must regenerate tests/catalog and commit it with the
    evidence, and its evidence-only skip must treat the catalog the same way."""
    publish = (WORKFLOWS / "publish-test-evidence.yml").read_text(encoding="utf-8")
    regen = publish.index("python qa-engine/catalog_manager.py\n")
    assert regen < publish.index("python qa-engine/catalog_manager.py --check")
    assert regen < publish.index('git add "$EVIDENCE_DIR" "$CATALOG_DIR"')
    assert "CATALOG_DIR: tests/catalog" in publish
    assert '-e "^$EVIDENCE_DIR/" -e "^$CATALOG_DIR/"' in publish


def test_bot_prs_dispatch_every_workflow_with_a_required_check():
    """A PR branch pushed with the Actions token starts no pull_request
    workflows, so a bot workflow dispatches them itself. Branch protection
    requires checks from five workflows: CI (backend, frontend, e2e,
    checkpoint, security, regression-fast-lane), Supply chain (sbom-and-scan,
    workflow-lint), Lint (Python) (ruff, mypy), Evidence check (catalog) and
    CodeQL (Analyze). Dispatching only ci.yml left evidence PR 204 blocked
    forever on the never-reported sbom-and-scan checks; the Dec 17 2026 required
    checks (S17) added the other three workflows."""
    dispatchers = [
        path
        for path in sorted(WORKFLOWS.glob("*.yml"))
        if 'gh workflow run ci.yml --ref "$BRANCH"' in path.read_text(encoding="utf-8")
    ]
    assert dispatchers, "expected at least one bot-PR workflow that dispatches CI"
    for path in dispatchers:
        text = path.read_text(encoding="utf-8")
        for workflow in REQUIRED_CHECK_WORKFLOWS:
            assert f'gh workflow run {workflow} --ref "$BRANCH"' in text, (path.name, workflow)


REQUIRED_CHECK_WORKFLOWS = (
    "ci.yml",
    "supply-chain.yml",
    "lint-python.yml",
    "evidence-check.yml",
    "codeql.yml",
)


@pytest.mark.parametrize("workflow", REQUIRED_CHECK_WORKFLOWS)
def test_required_check_workflows_can_be_dispatched(workflow):
    """Bot PRs get their required checks only through workflow_dispatch, so
    every workflow that owns a required check must accept it."""
    text = (WORKFLOWS / workflow).read_text(encoding="utf-8")
    triggers = text.split("\non:\n", 1)[1].split("\n\n", 1)[0]
    assert re.search(r"^  workflow_dispatch:", triggers, re.MULTILINE), workflow


# --- Playwright projects (gap review S9) ---------------------------------------

PLAYWRIGHT_CONFIG = (REPO_ROOT / "playwright.config.ts").read_text(encoding="utf-8")
NIGHTLY = (WORKFLOWS / "nightly-cross-browser.yml").read_text(encoding="utf-8")
# Playwright project -> browser binary the nightly job installs for it.
NIGHTLY_PROJECTS = {
    "firefox": "firefox",
    "webkit": "webkit",
    "mobile-chrome": "chromium",
    "mobile-safari": "webkit",
}


def test_phone_projects_use_real_device_descriptors():
    for project, device in (("mobile-chrome", "Pixel 7"), ("mobile-safari", "iPhone 14")):
        block = PLAYWRIGHT_CONFIG.split(f'name: "{project}"', 1)[1].split("}", 1)[0]
        assert f'devices["{device}"]' in block, project
        # Visual baselines exist for desktop Linux/Chromium only.
        assert (
            'testIgnore: "**/visual/**"' in PLAYWRIGHT_CONFIG.split(f'name: "{project}"', 1)[1].split("},", 2)[1]
            or 'testIgnore: "**/visual/**"' in block
        )


def test_extra_projects_exist_only_when_pw_all_browsers_is_set():
    """PR CI runs `npm run test:e2e` with no --project, so every project that is
    always defined runs on every PR. Only chromium may be always defined."""
    always, gated = PLAYWRIGHT_CONFIG.split('process.env.PW_ALL_BROWSERS === "1"', 1)
    projects = always.split("projects: [", 1)[1]
    assert re.findall(r'name: "([^"]+)"', projects) == ["chromium"]
    gated = gated.split(": []", 1)[0]
    assert sorted(re.findall(r'name: "([^"]+)"', gated)) == sorted(NIGHTLY_PROJECTS)


@pytest.mark.parametrize("workflow", sorted(p.name for p in WORKFLOWS.glob("*.yml")))
def test_only_the_nightly_job_enables_extra_projects(workflow):
    text = (WORKFLOWS / workflow).read_text(encoding="utf-8")
    if workflow == "nightly-cross-browser.yml":
        assert 'PW_ALL_BROWSERS: "1"' in text
    else:
        assert "PW_ALL_BROWSERS" not in text, workflow
        assert "--project=mobile" not in text and "--project mobile" not in text


def test_pr_e2e_job_runs_chromium_only():
    e2e = _jobs(CI)["e2e"]
    assert "npx playwright install --with-deps chromium" in e2e
    assert "npm run test:e2e -- --fail-on-flaky-tests" in e2e
    assert "--project" not in e2e


def test_nightly_matrix_runs_every_extra_project_with_its_browser():
    matrix = NIGHTLY.split("matrix:", 1)[1].split("    env:", 1)[0]
    pairs = dict(re.findall(r"- project: (\S+)\n\s+browser: (\S+)", matrix))
    assert pairs == NIGHTLY_PROJECTS
    assert 'npx playwright install --with-deps "${{ matrix.browser }}"' in NIGHTLY
    assert 'npx playwright test --project="${{ matrix.project }}"' in NIGHTLY
    # Two projects share webkit: artifact names must be per project.
    assert "name: nightly-e2e-${{ matrix.project }}" in NIGHTLY
