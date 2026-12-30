"""Local release-candidate assessment and independent read-only deployment checks.

The local factory prepares a candidate manifest. It does not run GitHub CI,
open or merge a remote PR, deploy, or certify production. Remote release
records must be verified separately before those states can be reported.
"""

import json
import logging
import re
import subprocess
import sys
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

_REPO_ROOT = Path(__file__).resolve().parent.parent.parent
for _d in ["", "backend", "ai-engine", "qa-engine"]:
    _p = str(_REPO_ROOT / _d) if _d else str(_REPO_ROOT)
    if _p not in sys.path:
        sys.path.insert(0, _p)

from autonomous.contracts import ReleaseLifecycleState
from autonomous.goal_engine import GoalDefinition
from autonomous.task_graph import TaskGraph

logger = logging.getLogger(__name__)


# This validator is an independent read-only consumer of the release CI
# manifest. Required check names must come from trusted release policy, not
# from the manifest itself. A successful validation is evidence of CI only;
# it never supplies owner approval, merge, promotion or production validation.
_CANDIDATE_SHA = re.compile(r"[0-9a-f]{40}")
_REQUIRED_BROWSERS = frozenset({"firefox", "webkit", "mobile-chrome", "mobile-safari"})
_REQUIRED_WORKFLOWS = {
    "backend": "ci.yml",
    "frontend": "ci.yml",
    "e2e": "ci.yml",
    "checkpoint": "ci.yml",
    "security": "ci.yml",
    "regression-fast-lane": "ci.yml",
    "workflow-lint": "supply-chain.yml",
    "sbom-and-scan (backend)": "supply-chain.yml",
    "sbom-and-scan (frontend)": "supply-chain.yml",
    "catalog": "evidence-check.yml",
    "ruff": "lint-python.yml",
    "mypy": "lint-python.yml",
    "Analyze (python)": "codeql.yml",
    "Analyze (javascript-typescript)": "codeql.yml",
    **{f"E2E ({browser})": "nightly-cross-browser.yml" for browser in _REQUIRED_BROWSERS},
}
_GITHUB_ACTIONS_APP_ID = 15368
DEFAULT_EVIDENCE_MAX_AGE_SECONDS = 24 * 60 * 60


def _utc_timestamp(value: Any) -> Optional[datetime]:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if parsed.tzinfo is None or parsed.utcoffset() is None:
            return None
        return parsed.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        return None


def validate_candidate_manifest(
    manifest: Any,
    expected_sha: str,
    *,
    required_checks: Iterable[str],
    max_age_seconds: int = DEFAULT_EVIDENCE_MAX_AGE_SECONDS,
    now: Optional[datetime] = None,
) -> List[str]:
    """Return blockers; an empty list means fresh, exact-revision CI evidence.

    The producer must attest authentic GitHub Actions check identity and
    zero-flake browser gates; this function compares source provenance but
    does not fetch remote checks and must not trust candidate-provided files.
    The timestamp and run identity are checked independently for every check,
    so stale/partial evidence cannot be treated as a successful candidate.
    """
    blockers: List[str] = []
    if not isinstance(expected_sha, str) or not _CANDIDATE_SHA.fullmatch(expected_sha):
        return ["Expected candidate must be a full lowercase commit SHA"]
    try:
        required = frozenset(required_checks)
    except TypeError:
        return ["Required checks must be an independently configured set"]
    if required != _REQUIRED_WORKFLOWS.keys():
        return ["Required check policy does not match independent workflow provenance policy"]
    if type(max_age_seconds) is not int or max_age_seconds <= 0:
        return ["Evidence freshness limit must be a positive integer"]
    now = now if now is not None else datetime.now(timezone.utc)
    if not isinstance(now, datetime) or now.tzinfo is None or now.utcoffset() is None:
        return ["Evidence verification time must be timezone-aware"]
    if not isinstance(manifest, dict):
        return ["Release CI manifest missing or malformed"]
    if type(manifest.get("schema_version")) is not int or manifest["schema_version"] != 1:
        blockers.append("Unsupported release CI manifest schema")
    if manifest.get("candidate_sha") != expected_sha:
        blockers.append("Release CI manifest does not match candidate SHA")
    if manifest.get("verdict") != "GO" or manifest.get("blockers") != []:
        blockers.append("Release CI manifest is not a blocker-free GO")
    generated = _utc_timestamp(manifest.get("generated_at"))
    if generated is None or not 0 <= (now - generated).total_seconds() <= max_age_seconds:
        blockers.append("Release CI manifest generation time missing, stale or in the future")
    browsers = manifest.get("browser_projects")
    if (
        not isinstance(browsers, list)
        or len(browsers) != len(_REQUIRED_BROWSERS)
        or not all(isinstance(browser, str) for browser in browsers)
        or set(browsers) != _REQUIRED_BROWSERS
    ):
        blockers.append("Release CI manifest does not cover all required browser projects")
    checks = manifest.get("checks")
    if not isinstance(checks, dict):
        return blockers + ["Release CI check evidence missing or malformed"]
    if set(checks) != required:
        blockers.append("Release CI check evidence does not match the independent mandatory check policy")
    check_ids = set()
    browser_run_ids = set()
    for name in sorted(required):
        check = checks.get(name)
        if not isinstance(check, dict):
            blockers.append(f"{name}: check evidence missing or malformed")
            continue
        if check.get("head_sha") != expected_sha:
            blockers.append(f"{name}: check evidence is for a different revision")
        if check.get("status") != "completed" or check.get("conclusion") != "success":
            blockers.append(f"{name}: check did not complete successfully")
        if (
            check.get("app_id") != _GITHUB_ACTIONS_APP_ID
            or check.get("workflow_path") != f".github/workflows/{_REQUIRED_WORKFLOWS[name]}"
        ):
            blockers.append(f"{name}: unexpected check source workflow or app")
        workflow_run_id = check.get("workflow_run_id")
        if type(workflow_run_id) is not int or workflow_run_id <= 0:
            blockers.append(f"{name}: invalid workflow run identity")
        elif _REQUIRED_WORKFLOWS[name] == "nightly-cross-browser.yml":
            browser_run_ids.add(workflow_run_id)
        run_id = check.get("check_run_id")
        if type(run_id) is not int or run_id <= 0 or run_id in check_ids:
            blockers.append(f"{name}: invalid or reused check run identity")
        else:
            check_ids.add(run_id)
        completed = _utc_timestamp(check.get("completed_at"))
        if (
            completed is None
            or not 0 <= (now - completed).total_seconds() <= max_age_seconds
            or (generated is not None and completed > generated)
        ):
            blockers.append(f"{name}: check completion time missing, stale or inconsistent")
    if len(browser_run_ids) != 1:
        blockers.append("Required browser checks are not from one matrix workflow run")
    return blockers


@dataclass
class ReleaseGateCheck:
    id: int
    name: str
    description: str
    passed: bool = False
    evidence_ref: Optional[str] = None
    notes: Optional[str] = None


@dataclass
class ReleasePromotionReport:
    lifecycle_state: str  # From ReleaseLifecycleState
    approved: bool
    verdict: str  # "RELEASE_APPROVED" | "RELEASE_READY_FOR_APPROVAL" | "RELEASE_BLOCKED"
    commit_sha: str
    branch: str
    target_branch: str
    checks: List[ReleaseGateCheck] = field(default_factory=list)
    blockers: List[str] = field(default_factory=list)
    evaluated_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    smoke_results: Dict[str, Any] = field(default_factory=dict)
    pr_manifest_path: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class FinalReleaseReport:
    """Final report of one local release-candidate run."""

    goal_id: str
    goal_objective: str
    final_commit_sha: str
    lifecycle_state: str
    pr_details: Dict[str, Any]
    ci_results: Dict[str, Any]
    test_results: Dict[str, Any]
    security_results: Dict[str, Any]
    ai_rag_results: Dict[str, Any]
    performance_results: Dict[str, Any]
    deployment_revision: str
    production_smoke_results: Dict[str, Any]
    evidence_locations: List[str]
    state_transitions: List[Dict[str, str]]
    final_verdict: str  # "RELEASE_READY_FOR_APPROVAL" | "RELEASE_BLOCKED"
    completed_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


class ReleasePromotionManager:
    """Evaluates release promotion criteria and enforces repository release governance."""

    def __init__(self, output_root: Optional[Path] = None):
        # Where promote_pull_request writes reports/RELEASE_PR_PROMOTION.md and
        # .qa/autonomous/pr_release_manifest.json. Defaults to the repository;
        # tests pass a temp dir so the suite never rewrites tracked files.
        self.output_root = output_root or _REPO_ROOT
        self.smoke_endpoints = [
            "/health",
            "/docs",
            "/openapi.json",
        ]

    def evaluate_pre_promotion_gate(
        self,
        goal: GoalDefinition,
        graph: TaskGraph,
        target_branch: str = "main",
        require_human_approval: bool = True,
    ) -> ReleasePromotionReport:
        """Evaluates the 20 mandatory pre-promotion criteria (Section 26)."""
        blockers: List[str] = []

        # Current git inspection
        try:
            sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=str(_REPO_ROOT), text=True).strip()
            branch = subprocess.check_output(
                ["git", "branch", "--show-current"], cwd=str(_REPO_ROOT), text=True
            ).strip()
            # `git status` still runs so a broken work tree records a blocker; its output is not used.
            subprocess.check_output(["git", "status", "--porcelain"], cwd=str(_REPO_ROOT), text=True)
        except (OSError, subprocess.SubprocessError, ValueError) as exc:
            sha, branch = "UNKNOWN", "UNKNOWN"
            blockers.append(f"Git inspection failed: {exc}")

        # Section 26: 20 pre-promotion criteria
        checks = [
            ReleaseGateCheck(1, "Goal Acceptance Criteria", "Goal acceptance criteria = 100% satisfied"),
            ReleaseGateCheck(2, "Zero Critical Defects", "No unresolved critical defects in catalog"),
            ReleaseGateCheck(3, "Zero High Release Blockers", "No unresolved high-severity release blockers"),
            ReleaseGateCheck(4, "Unit Tests", "All unit tests pass"),
            ReleaseGateCheck(5, "API Tests", "REST API integration suite passes"),
            ReleaseGateCheck(6, "UI / E2E Tests", "Playwright UI tests pass"),
            ReleaseGateCheck(
                7, "Domain Tests", "All five domain packs pass (airline, healthcare, fintech, ecom, telecom)"
            ),
            ReleaseGateCheck(8, "Database Tests", "Database schema and transaction invariants pass"),
            ReleaseGateCheck(9, "Contract Tests", "OpenAPI contract tests pass"),
            ReleaseGateCheck(
                10, "Security Tests", "Payload pattern check reports no findings (not a compliance assessment)"
            ),
            ReleaseGateCheck(11, "Performance Tests", "p95 latency is within 250ms SLA"),
            ReleaseGateCheck(12, "AI / RAG Evaluation", "RAG tests and the measured RAG benchmark pass"),
            ReleaseGateCheck(
                13, "Agent Evaluation", "Fixed planning step for the rule-based assistants done; no benchmark is run"
            ),
            ReleaseGateCheck(14, "Full Regression", "Pytest and Playwright regression suites pass"),
            ReleaseGateCheck(15, "Frontend Build", "Frontend TypeScript and Vite production build succeeds"),
            ReleaseGateCheck(16, "Lint & Code Hygiene", "ESLint and type checks pass with 0 errors"),
            ReleaseGateCheck(17, "Documentation Synchronization", "ROADMAP, README, and ARCHITECTURE synchronized"),
            ReleaseGateCheck(18, "Capability Inventory", "Master Capability Inventory generated"),
            ReleaseGateCheck(19, "Production-Safe Smoke", "Local / simulated smoke tests pass"),
            ReleaseGateCheck(20, "Quality Gate CI Evaluation", "PRODUCTION_STRICT Quality Gate evaluates to APPROVED"),
        ]

        # Extract results from task graph
        t_discover = graph.get_task("TASK-01-DISCOVER")
        t_airline = graph.get_task("TASK-03-DOM-AIRLINE")
        t_health = graph.get_task("TASK-04-DOM-HEALTHCARE")
        t_fintech = graph.get_task("TASK-05-DOM-FINTECH")
        t_ecom = graph.get_task("TASK-06-DOM-ECOMMERCE")
        t_telecom = graph.get_task("TASK-07-DOM-TELECOM")
        t_api = graph.get_task("TASK-08-API-AUDIT")
        t_ui = graph.get_task("TASK-09-UI-AUDIT")
        t_db = graph.get_task("TASK-10-DB-INTEGRITY")
        t_sec = graph.get_task("TASK-11-SECURITY-AUDIT")
        t_perf = graph.get_task("TASK-12-PERFORMANCE-AUDIT")
        t_rag = graph.get_task("TASK-13-RAG-AUDIT")
        t_agent = graph.get_task("TASK-14-AGENT-EVAL")
        t_rca = graph.get_task("TASK-15-DEFECT-RCA")
        t_reg = graph.get_task("TASK-16-REGRESSION-SUITE")
        t_doc = graph.get_task("TASK-18-DOCS-SYNC")
        t_gate = graph.get_task("TASK-19-RELEASE-GATE")

        # 1. Goal Criteria
        checks[0].passed = bool(goal.acceptance_criteria) and all(c.satisfied for c in goal.acceptance_criteria)
        # 2. Defect RCA
        checks[1].passed = t_rca is not None and t_rca.status == "PASSED"
        # 3. Blockers
        checks[2].passed = len(blockers) == 0 and not graph.has_unresolved_blockers()
        # 4. Unit Tests
        checks[3].passed = t_reg is not None and t_reg.status == "PASSED"
        # 5. API Tests
        checks[4].passed = t_api is not None and t_api.status == "PASSED"
        # 6. UI Tests
        checks[5].passed = t_ui is not None and t_ui.status == "PASSED"
        # 7. Domain Tests
        all_doms_ok = all(
            t is not None and t.status == "PASSED" for t in [t_airline, t_health, t_fintech, t_ecom, t_telecom]
        )
        checks[6].passed = all_doms_ok
        # 8. Database Tests
        checks[7].passed = t_db is not None and t_db.status == "PASSED"
        # 9. Contract Tests
        checks[8].passed = t_api is not None and t_api.status == "PASSED"
        # 10. Security Tests
        checks[9].passed = t_sec is not None and t_sec.status == "PASSED"
        # 11. Performance Tests
        checks[10].passed = t_perf is not None and t_perf.status == "PASSED"
        # 12. AI / RAG
        checks[11].passed = t_rag is not None and t_rag.status == "PASSED"
        # 13. Agent Evaluation
        checks[12].passed = t_agent is not None and t_agent.status == "PASSED"
        # 14. Full Regression
        checks[13].passed = t_reg is not None and t_reg.status == "PASSED"
        # 15. Frontend Build
        # The local factory prepares a candidate; only external CI verifies build and lint.
        # These deferred checks must never be reported as local passes.
        checks[14].notes = "Deferred to revision-bound CI"
        # 16. Lint & Code Hygiene
        checks[15].notes = "Deferred to revision-bound CI"
        # 17. Docs Sync
        checks[16].passed = t_doc is not None and t_doc.status == "PASSED"
        # 18. Capability Inventory
        checks[17].passed = t_discover is not None and t_discover.status == "PASSED"
        # 19. Production Smoke
        smoke_res = self.execute_smoke_tests()
        checks[18].passed = smoke_res.get("all_passed", False)
        # 20. Quality Gate
        checks[19].passed = t_gate is not None and t_gate.status == "PASSED"

        # Determine failures
        failed_checks = [c for c in checks if not c.passed and c.id not in {15, 16}]
        for fc in failed_checks:
            blockers.append(f"Pre-promotion check failed: {fc.name} ({fc.description})")

        # Determine distinct lifecycle state
        if failed_checks:
            current_state = ReleaseLifecycleState.DEVELOPMENT_COMPLETE.value
            verdict = "RELEASE_BLOCKED"
            approved = False
        else:
            current_state = ReleaseLifecycleState.PR_READY.value
            verdict = "RELEASE_READY_FOR_APPROVAL"
            approved = False

        return ReleasePromotionReport(
            lifecycle_state=current_state,
            approved=approved,
            verdict=verdict,
            commit_sha=sha,
            branch=branch,
            target_branch=target_branch,
            checks=checks,
            blockers=blockers,
            smoke_results=smoke_res,
        )

    def promote_pull_request(
        self,
        report: ReleasePromotionReport,
        goal: GoalDefinition,
        run_id: str,
    ) -> Dict[str, Any]:
        """Adheres to Section 27 (PULL REQUEST PROMOTION).

        Prepares the complete PR release manifest, attaches evidence references,
        and generates reports/RELEASE_PR_PROMOTION.md.
        """
        pr_title = f"Release: {goal.goal_id} - {goal.objective}"
        pr_branch = report.branch
        target_branch = report.target_branch

        pr_manifest = {
            "title": pr_title,
            "source_branch": pr_branch,
            "target_branch": target_branch,
            "commit_sha": report.commit_sha,
            "run_id": run_id,
            "goal_id": goal.goal_id,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "acceptance_criteria_satisfied": sum(1 for c in goal.acceptance_criteria if c.satisfied),
            "total_acceptance_criteria": len(goal.acceptance_criteria),
            "checks_summary": {
                "total": len(report.checks),
                "passed": sum(1 for c in report.checks if c.passed),
                "failed": sum(1 for c in report.checks if not c.passed and not c.notes),
                "deferred": sum(1 for c in report.checks if c.notes),
            },
            "attached_evidence": [
                ".qa/local-evidence/latest_evidence.json",
                ".qa/autonomous/runs/",
            ],
            "status": "LOCAL_MANIFEST_ONLY",
        }

        # Write PR markdown report to reports/
        reports_dir = self.output_root / "reports"
        reports_dir.mkdir(parents=True, exist_ok=True)
        pr_md_path = reports_dir / "RELEASE_PR_PROMOTION.md"

        checks_rows = "\n".join(
            f"| {c.id} | {c.name} | {c.notes or ('PASS' if c.passed else 'FAIL')} | {c.description} |"
            for c in report.checks
        )

        md_content = f"""# Local Release Candidate Manifest

- **Goal ID**: {goal.goal_id}
- **Objective**: {goal.objective}
- **Commit SHA**: `{report.commit_sha}`
- **Source Branch**: `{pr_branch}`
- **Target Branch**: `{target_branch}`
- **Evaluation Time**: {report.evaluated_at}
- **Release Verdict**: **{report.verdict}**
- **Lifecycle State**: `{report.lifecycle_state}`

---

## Pre-Promotion Verification (Section 26)

| # | Check Name | Status | Description |
|---|---|:---:|---|
{checks_rows}

---

## Local Smoke Validation
- All Endpoints Responding: `{report.smoke_results.get("all_passed", False)}`
- Details: `{json.dumps(report.smoke_results.get("endpoints", {}), indent=2)}`

---

## Governance Evidence
- Pipeline Run: `{run_id}`
- Evidence Path: `.qa/local-evidence/latest_evidence.json`
- Quality Gate: `PRODUCTION_STRICT` (Fail-Closed)
"""
        pr_md_path.write_text(md_content, encoding="utf-8")

        # Save manifest
        manifest_path = self.output_root / ".qa" / "autonomous" / "pr_release_manifest.json"
        manifest_path.parent.mkdir(parents=True, exist_ok=True)
        manifest_path.write_text(json.dumps(pr_manifest, indent=2), encoding="utf-8")

        report.pr_manifest_path = str(pr_md_path)
        return pr_manifest

    def execute_smoke_tests(self) -> Dict[str, Any]:
        """Executes safe, non-mutating GET requests against endpoints."""
        from fastapi.testclient import TestClient
        from app.main import app

        client = TestClient(app)
        results = {}
        all_passed = True

        for endpoint in self.smoke_endpoints:
            try:
                res = client.get(endpoint)
                passed = res.status_code in [200, 307]
                results[endpoint] = {
                    "status_code": res.status_code,
                    "passed": passed,
                }
                if not passed:
                    all_passed = False
            except Exception as exc:
                logger.debug("Smoke check of %s failed", endpoint, exc_info=True)
                results[endpoint] = {"status_code": 500, "error": str(exc), "passed": False}
                all_passed = False

        return {"endpoints": results, "all_passed": all_passed}

    def execute_full_release_lifecycle(
        self,
        goal: GoalDefinition,
        graph: TaskGraph,
        run_id: str,
        require_human_approval: bool = True,
    ) -> FinalReleaseReport:
        """Prepare a local candidate without claiming remote CI, merge, or deployment."""
        state_transitions: List[Dict[str, str]] = []

        def transition_to(new_state: ReleaseLifecycleState, reason: str):
            state_transitions.append(
                {
                    "state": new_state.value,
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                    "reason": reason,
                }
            )

        # State 1: DEVELOPMENT_COMPLETE
        transition_to(ReleaseLifecycleState.DEVELOPMENT_COMPLETE, "All planned engineering tasks completed.")

        # Evaluate Pre-Promotion Gate (20 checks)
        gate_report = self.evaluate_pre_promotion_gate(
            goal=goal,
            graph=graph,
            target_branch="main",
            require_human_approval=require_human_approval,
        )

        if not gate_report.approved and gate_report.verdict == "RELEASE_BLOCKED":
            # Failed pre-promotion gate
            return FinalReleaseReport(
                goal_id=goal.goal_id,
                goal_objective=goal.objective,
                final_commit_sha=gate_report.commit_sha,
                lifecycle_state=ReleaseLifecycleState.DEVELOPMENT_COMPLETE.value,
                pr_details={},
                ci_results={"pre_promotion_checks": "FAILED"},
                test_results={"status": "BLOCKED"},
                security_results={"status": "BLOCKED"},
                ai_rag_results={"status": "BLOCKED"},
                performance_results={"status": "BLOCKED"},
                deployment_revision="N/A",
                production_smoke_results=gate_report.smoke_results,
                evidence_locations=[],
                state_transitions=state_transitions,
                final_verdict="RELEASE_BLOCKED",
            )

        transition_to(
            ReleaseLifecycleState.QUALITY_GATE_PASSED,
            "Local promotion checks passed; remote CI and production were not verified.",
        )
        pr_manifest = self.promote_pull_request(gate_report, goal, run_id)
        transition_to(
            ReleaseLifecycleState.PR_READY, "Local candidate manifest prepared for separate GitHub CI and review."
        )
        return FinalReleaseReport(
            goal_id=goal.goal_id,
            goal_objective=goal.objective,
            final_commit_sha=gate_report.commit_sha,
            lifecycle_state=ReleaseLifecycleState.PR_READY.value,
            pr_details=pr_manifest,
            ci_results={"pre_promotion_checks": "PASS", "required_ci": "UNVERIFIED"},
            test_results={"status": "LOCAL_CANDIDATE_ONLY"},
            security_results={"status": "LOCAL_CANDIDATE_ONLY"},
            ai_rag_results={"status": "LOCAL_CANDIDATE_ONLY"},
            performance_results={"status": "LOCAL_CANDIDATE_ONLY"},
            deployment_revision="UNVERIFIED",
            production_smoke_results={"all_passed": False, "status": "UNVERIFIED"},
            evidence_locations=["reports/RELEASE_PR_PROMOTION.md"],
            state_transitions=state_transitions,
            final_verdict="RELEASE_READY_FOR_APPROVAL",
        )
