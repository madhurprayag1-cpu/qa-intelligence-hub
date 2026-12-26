"""CI and supply-chain hygiene checks (roadmap P2-15, gap review S16).

Plain-text checks on the workflow files, vercel.json and the requirements
files. No PyYAML: CI's backend job does not install it.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest
from tests.helpers.workflows import workflow_jobs as _jobs

REPO_ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS = REPO_ROOT / ".github" / "workflows"
CI = (WORKFLOWS / "ci.yml").read_text(encoding="utf-8")


def _requirement_lines(path: Path) -> list[str]:
    return [
        line.strip()
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]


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


def _step_script(workflow_text: str, step: str) -> str:
    """The shell script of one named step, as the runner gets it."""
    block = workflow_text.split(f"- name: {step}\n", 1)[1].split("\n        run: |\n", 1)[1]
    lines = []
    for line in block.splitlines():
        if line.strip() and not line.startswith(" " * 10):
            break
        lines.append(line)
    return textwrap.dedent("\n".join(lines))


# --- ci.yml: API breaking-change gate, run as a script --------------------------

BASELINE = ".qa/openapi-baseline.json"
NO_SHA = "0" * 40


def _spec(*paths: str) -> str:
    operation = {"get": {"responses": {"200": {"description": "ok"}}}}
    return json.dumps({"openapi": "3.1.0", "info": {}, "paths": dict.fromkeys(paths, operation)})


class _GateSandbox:
    """A shallow clone of a small remote, with the gate's Python and sleep replaced.

    `export` writes `head_spec`; `diff` runs the real qa-engine/openapi_diff.py.
    """

    def __init__(self, root: Path) -> None:
        self.root = root
        self.remote, self.work, self.bin = root / "remote", root / "work", root / "bin"
        self.head_spec = root / "head.json"
        self.head_spec.write_text(_spec("/a", "/b"), encoding="utf-8")
        self.remote.mkdir()
        self.bin.mkdir()
        self._git(self.remote, "init", "--quiet", "--initial-branch=main")
        self._git(self.remote, "config", "uploadpack.allowAnySHA1InWant", "true")
        diff = REPO_ROOT / "qa-engine" / "openapi_diff.py"
        self._stub(
            "python",
            f'if [ "$2" = export ]; then cp "{self.head_spec}" "$4"; else shift; exec "{sys.executable}" "{diff}" "$@"; fi',
        )
        self._stub("sleep", f'echo "$1" >> "{root / "sleeps"}"')

    def _stub(self, name: str, body: str) -> None:
        path = self.bin / name
        path.write_text(f"#!/bin/sh\n{body}\n", encoding="utf-8")
        path.chmod(0o755)

    def _env(self) -> dict[str, str]:
        env = {key: value for key, value in os.environ.items() if not key.startswith(("GIT_", "GITHUB_"))}
        identity = {f"GIT_{who}_{what}": "test" for who in ("AUTHOR", "COMMITTER") for what in ("NAME", "EMAIL")}
        return {**env, **identity, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}

    def _git(self, cwd: Path, *args: str) -> str:
        done = subprocess.run(["git", *args], cwd=cwd, env=self._env(), check=True, capture_output=True, text=True)
        return done.stdout.strip()

    def commit(self, baseline: str | None) -> str:
        """Commit this baseline (None: no baseline file) on the remote's main."""
        path = self.remote / BASELINE
        path.parent.mkdir(exist_ok=True)
        path.unlink(missing_ok=True)
        if baseline is not None:
            path.write_text(baseline, encoding="utf-8")
        self._git(self.remote, "add", "--all")
        self._git(self.remote, "commit", "--quiet", "--allow-empty", "-m", "change")
        return self._git(self.remote, "rev-parse", "HEAD")

    def checkout(self, depth: int = 2) -> None:
        self._git(self.root, "clone", "--quiet", f"--depth={depth}", self.remote.as_uri(), str(self.work))

    def break_remote(self) -> None:
        self._git(self.work, "remote", "set-url", "origin", (self.root / "gone").as_uri())

    def run(self, base_sha: str, event: str = "pull_request", first_baseline: str = "false") -> tuple[int, str]:
        env = {
            **self._env(),
            "PATH": f"{self.bin}{os.pathsep}{os.environ['PATH']}",
            "GITHUB_EVENT_NAME": event,
            "GITHUB_STEP_SUMMARY": str(self.root / "summary.md"),
            "BASE_SHA": base_sha,
            "FIRST_BASELINE": first_baseline,
        }
        script = self.root / "step.sh"
        script.write_text(_step_script(CI, "API breaking-change gate"), encoding="utf-8")
        done = subprocess.run(
            ["bash", "-e", str(script)], cwd=self.work, env=env, capture_output=True, text=True, timeout=60
        )
        return done.returncode, done.stdout + done.stderr


@pytest.fixture
def gate(tmp_path):
    return _GateSandbox(tmp_path)


@pytest.mark.parametrize(
    ("base_paths", "code", "verdict"), [(("/a", "/b"), 0, "PASSED"), (("/a", "/b", "/removed"), 1, "FAILED")]
)
@pytest.mark.parametrize(("event", "depth"), [("pull_request", 2), ("pull_request", 1), ("push", 1)])
def test_api_gate_compares_with_the_base(gate, base_paths, code, verdict, event, depth):
    """Depth 2 holds the base already; with depth 1 the step fetches it."""
    base = gate.commit(_spec(*base_paths))
    gate.commit(_spec("/a", "/b"))
    gate.checkout(depth)
    result, output = gate.run(base, event)
    assert result == code, output
    assert verdict in output + (gate.root / "summary.md").read_text(encoding="utf-8")


def test_api_gate_needs_no_fetch_when_the_checkout_holds_the_base(gate):
    base = gate.commit(_spec("/a", "/b", "/removed"))
    gate.commit(_spec("/a", "/b"))
    gate.checkout()
    gate.break_remote()
    assert gate.run(base)[0] == 1
    assert gate.run(gate.commit(_spec("/a")))[0] == 1  # not in the checkout, cannot be fetched
    assert re.search(r"^          fetch-depth: 2$", _jobs(CI)["backend"], re.M)


@pytest.mark.parametrize("event", ["pull_request", "push"])
def test_api_gate_fails_when_the_base_cannot_be_fetched(gate, event):
    base = gate.commit(_spec("/a", "/b"))
    gate.commit(_spec("/a", "/b"))
    gate.checkout(depth=1)
    gate.break_remote()
    code, output = gate.run(base, event)
    assert code == 1, output
    assert f"::error title=API breaking-change gate::Could not fetch the base revision {base}" in output
    assert "skipped" not in output
    assert len((gate.root / "sleeps").read_text(encoding="utf-8").splitlines()) == 3  # three tries


def test_api_gate_fails_when_the_base_has_no_baseline(gate):
    base = gate.commit(None)
    gate.commit(_spec("/a", "/b"))
    gate.checkout()
    code, output = gate.run(base)
    assert code == 1, output
    assert f"has no {BASELINE}, so nothing was compared" in output
    # Only the change that adds the first baseline says so, and only then it is a skip.
    code, output = gate.run(base, first_baseline="true")
    assert (code, "Breaking-change diff skipped" in output) == (0, True), output
    assert 'FIRST_BASELINE: "false"' in _jobs(CI)["backend"]


def test_api_gate_first_baseline_switch_does_not_skip_a_real_comparison(gate):
    base = gate.commit(_spec("/a", "/b", "/removed"))
    gate.commit(_spec("/a", "/b"))
    gate.checkout()
    assert gate.run(base, first_baseline="true")[0] == 1


@pytest.mark.parametrize(
    ("event", "base_sha", "code"),
    [
        ("workflow_dispatch", "", 0),
        ("push", NO_SHA, 0),
        ("push", "", 1),
        ("pull_request", "", 1),
        ("pull_request", NO_SHA, 1),
    ],
)
def test_api_gate_skips_only_runs_without_a_base(gate, event, base_sha, code):
    gate.commit(_spec("/a", "/b"))
    gate.checkout()
    result, output = gate.run(base_sha, event)
    assert result == code, output
    assert ("skipped" in output) == (code == 0)


# --- supply-chain.yml / alerts ------------------------------------------------


def test_grype_gate_fails_on_fixable_high():
    text = (WORKFLOWS / "supply-chain.yml").read_text(encoding="utf-8")
    gate = text.split("Gate on fixable Critical and High vulnerabilities", 1)[1].split("- name:", 1)[0]
    assert 'severity == "High" and .vulnerability.fix.state == "fixed"' in gate
    assert "exit 1" in gate


@pytest.mark.parametrize(
    ("report", "code"),
    [
        ('{"matches": []}', 0),
        ('{"matches": [{"vulnerability": {"severity": "High", "fix": {"state": "fixed"}}}]}', 1),
        ("", 1),
        ("{}", 1),
        (None, 1),
    ],
)
def test_grype_gate_fails_without_a_readable_report(tmp_path, report, code):
    """An empty report counted as zero findings, so the gate passed."""
    workflow = (WORKFLOWS / "supply-chain.yml").read_text(encoding="utf-8")
    script = _step_script(workflow, "Gate on fixable Critical and High vulnerabilities")
    if report is not None:
        (tmp_path / "grype-backend.json").write_text(report, encoding="utf-8")
    done = subprocess.run(
        ["bash", "-e", "-c", script],
        cwd=tmp_path,
        env={**os.environ, "IMAGE": "backend"},
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert done.returncode == code, done.stdout + done.stderr


def test_image_gate_texts_match_the_gate():
    """The gate fails on fixable Critical and fixable High; the texts say so."""
    grype = (REPO_ROOT / ".grype.yaml").read_text(encoding="utf-8")
    doc = (REPO_ROOT / "docs" / "SUPPLY_CHAIN.md").read_text(encoding="utf-8")
    assert "fails on any Critical or High vulnerability with a fix available" in grype
    row = next(line for line in doc.splitlines() if line.startswith("| Image vulnerability scan |"))
    assert "Critical or High with a fix available" in row
    assert "Extend the image gate to fixable High" not in doc


# A command that runs third-party package code.
INSTALLS = re.compile(r"\b(?:pip install|npm (?:ci|install|i|run)|npx)\b")


@pytest.mark.parametrize("workflow", sorted(p.name for p in WORKFLOWS.glob("*.yml")))
def test_only_jobs_that_push_keep_the_token_and_they_install_nothing(workflow):
    """A checkout that keeps the token leaves it readable to every later step."""
    for job, block in _jobs((WORKFLOWS / workflow).read_text(encoding="utf-8")).items():
        code = "\n".join(line for line in block.splitlines() if not line.lstrip().startswith("#"))
        pushes = re.search(r"\bgit push\b", code) is not None
        keeps = "persist-credentials: true" in code
        assert keeps == pushes, f"{workflow}: job '{job}' pushes={pushes} but keeps the token={keeps}"
        if pushes or re.search(r"^      contents: write\b", code, re.M):
            assert not INSTALLS.search(code), f"{workflow}: job '{job}' can write and installs packages"


def test_no_workflow_grants_write_access_to_every_job():
    for path in sorted(WORKFLOWS.glob("*.yml")):
        top = path.read_text(encoding="utf-8").split("\njobs:\n", 1)[0]
        block = re.search(r"^permissions:(.*(?:\n  .*)*)", top, re.M)
        assert block, f"{path.name}: no top-level permissions"
        assert "write" not in block.group(1), f"{path.name}: give write access to one job, not to all"


def test_smoke_reports_are_kept_as_long_as_the_metrics_window():
    metrics = (WORKFLOWS / "qa-value-metrics.yml").read_text(encoding="utf-8")
    smoke = (WORKFLOWS / "post-deploy-smoke.yml").read_text(encoding="utf-8")
    window = int(re.search(r'WINDOW_DAYS: "(\d+)"', metrics).group(1))
    assert int(re.search(r"retention-days: (\d+)", smoke).group(1)) >= window


def test_every_zap_override_has_a_review_date():
    """An override stays until someone looks at it again, so it names the day."""
    comments: list[str] = []
    rules = 0
    for line in (REPO_ROOT / ".zap" / "rules.tsv").read_text(encoding="utf-8").splitlines():
        if line.startswith("#"):
            comments.append(line)
        elif line.strip():
            rules += 1
            assert re.fullmatch(r"# review-by: \d{4}-\d{2}-\d{2}", comments[-1] if comments else ""), line
            comments = []
    assert rules, "no override left: drop this check"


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


def test_evidence_publish_builds_read_only_and_pushes_without_packages():
    text = (WORKFLOWS / "publish-test-evidence.yml").read_text(encoding="utf-8")
    jobs = _jobs(text)
    build, publish = jobs["build"], jobs["publish"]
    assert "\npermissions: {}\n" in text
    assert re.findall(r"^      ([a-z-]+): (read|write)\b", build, re.M)[:2] == [
        ("contents", "read"),
        ("actions", "read"),
    ]
    assert ": write" not in build
    assert "catalog_manager.py" in build and "catalog_manager.py" not in publish
    assert "actions/upload-artifact@" in build and "actions/download-artifact@" in publish
    assert "setup-python" not in publish and "setup-node" not in publish
    # Both jobs work on one commit of main, even when main moves in between.
    assert "ref: ${{ needs.build.outputs.base }}" in publish
    assert re.search(r"^    needs: build$", publish, re.M)
    assert re.search(r"^    if: needs\.build\.outputs\.skip == ''$", publish, re.M)
    assert "needs: [build, publish]" in jobs["alert"]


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
