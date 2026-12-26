"""Scripted pipeline runner for the local QA checks (docs/ENGINEERING_PRINCIPLES.md).

Runs a fixed list of steps in a fixed order. No step calls a language model:
    DISCOVER -> PLAN -> PYTEST -> PLAYWRIGHT (optional) -> COLLECT EVIDENCE
    -> PAYLOAD PATTERN CHECK -> TEMPLATE PATCH CHECK (optional) -> QUALITY GATE
- The gate reads the RAG scores from the benchmark report. Without a report of
  the current revision they are "not measured" and the gate fails. The same holds
  for the payload pattern report: unreadable means "not evaluated".
- The patch check looks at a stored patch and never applies it, so it does not
  reduce the number of open defects.
- Nothing is deployed or merged from here.
"""

import argparse
import asyncio
import json
import logging
import os
import subprocess
import sys
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

_REPO_ROOT = Path(__file__).resolve().parent.parent
for _d in ["", "backend", "ai-engine", "qa-engine"]:
    _p = str(_REPO_ROOT / _d) if _d else str(_REPO_ROOT)
    if _p not in sys.path:
        sys.path.insert(0, _p)

if sys.stdout and hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except (OSError, ValueError):  # io.UnsupportedOperation, or a closed/detached stream
        pass

from catalog_manager import CollectionError, generate_and_save_catalogs
from evidence_engine import EvidenceEngine, get_current_git_sha
from autonomous.rag_report import RagMeasurement, evaluate_gate_with_rag, read_rag_measurement
from quality_gate import PRESET_POLICIES, QualityGateInput, QualityGateResult
from domain_registry import domain_registry
from regression_selector import select_regression_tests
from governance_controls import validate_execution_policy
from process_control import run_with_process_tree_timeout

logger = logging.getLogger(__name__)


@dataclass
class LoopPhaseResult:
    phase_name: str
    status: str  # "PASSED" | "FAILED" | "SKIPPED" | "NOT_EVALUATED"
    duration_ms: float
    details: Dict[str, Any] = field(default_factory=dict)
    errors: List[str] = field(default_factory=list)


@dataclass
class AutonomousRunReport:
    run_id: str
    timestamp: str
    overall_status: str  # "PRODUCTION_READY" | "CONDITIONAL" | "NOT_READY"
    total_duration_sec: float
    phases: List[LoopPhaseResult]
    total_capabilities: int
    executed_tests: int
    passed_tests: int
    failed_tests: int
    security_status: str  # "PASSED" | "FAILED" | "NOT_EVALUATED"
    quality_gate_status: str
    defects_found: int
    defects_fixed: int
    remaining_defects: int
    evidence_run_id: Optional[str] = None


def _committed_capability_count() -> int:
    """Entries of the catalog file as it is; 0 when there is none to read."""
    try:
        catalog = json.loads((_REPO_ROOT / "tests" / "catalog" / "master_catalog.json").read_text(encoding="utf-8"))
        return int(catalog["summary"]["total_capabilities"])
    except (OSError, ValueError, KeyError, TypeError):
        return 0


class DiscoveryAgent:
    """Collects the tests, writes the catalog and lists the domain packs."""

    def run(self) -> Dict[str, Any]:
        start = time.perf_counter()
        domains = domain_registry.list_domain_ids()
        try:
            catalog_summary = generate_and_save_catalogs()
        except CollectionError as exc:
            return {
                "status": "FAILED",
                "elapsed_ms": (time.perf_counter() - start) * 1000,
                "total_capabilities": _committed_capability_count(),
                "domains": domains,
                "error": f"Test catalog not changed: {exc}",
            }
        elapsed = (time.perf_counter() - start) * 1000
        return {
            "status": "PASSED",
            "elapsed_ms": elapsed,
            "total_capabilities": catalog_summary["summary"]["total_capabilities"],
            "domains": domains,
            "by_domain": catalog_summary["summary"]["by_domain"],
            "by_layer": catalog_summary["summary"]["by_layer"],
        }


class PlanningAgent:
    """Plans execution scope based on catalog or PR change impact."""

    def run(self, filter_domain: Optional[str] = None, diff_files: Optional[List[str]] = None) -> Dict[str, Any]:
        start = time.perf_counter()
        if diff_files:
            plan = select_regression_tests(diff_files)
            impacted = plan.test_files
        else:
            impacted = ["tests/"]

        elapsed = (time.perf_counter() - start) * 1000
        return {
            "status": "PASSED",
            "elapsed_ms": elapsed,
            "filter_domain": filter_domain or "ALL",
            "impacted_targets": impacted,
            "execution_strategy": "FULL_PARALLEL_SAFE",
        }


def _get_python_executable() -> str:
    py_candidates = [
        _REPO_ROOT / "backend" / ".venv" / "Scripts" / "python.exe",
        _REPO_ROOT / "backend" / ".venv" / "bin" / "python",
        _REPO_ROOT / ".venv" / "Scripts" / "python.exe",
        _REPO_ROOT / ".venv" / "bin" / "python",
    ]
    for candidate in py_candidates:
        if candidate.exists():
            return str(candidate)
    return sys.executable


def _get_orchestration_timeout_seconds() -> int:
    """Validate runtime execution bounds before starting subprocess work."""
    try:
        policy = {
            "retries": int(os.getenv("QA_MAX_RETRIES", "0")),
            "timeout_seconds": int(os.getenv("QA_ORCHESTRATOR_TIMEOUT_SECONDS", "600")),
            "workers": int(os.getenv("QA_MAX_WORKERS", "1")),
            "allow_production_mutations": os.getenv("QA_ALLOW_PRODUCTION_MUTATIONS", "false").strip().lower()
            in {"1", "true", "yes"},
        }
    except (TypeError, ValueError):
        raise ValueError("Invalid runtime execution policy environment values")
    result = validate_execution_policy(policy)
    if not result.passed:
        raise ValueError("; ".join(result.errors))
    return policy["timeout_seconds"]


class ExecutionAgent:
    """Executes hermetic test suites, generates reports, and captures raw output."""

    def run_pytest(self, junit_xml_path: Path) -> Tuple[int, str]:
        """Runs pytest with JUnit XML output."""
        try:
            timeout_seconds = _get_orchestration_timeout_seconds()
        except ValueError as exc:
            return 1, f"Execution policy rejected: {exc}"
        junit_xml_path.parent.mkdir(parents=True, exist_ok=True)
        # Never reuse evidence from a prior run, including timeout/failure paths.
        junit_xml_path.unlink(missing_ok=True)
        py_exe = _get_python_executable()

        cmd = [py_exe, "-m", "pytest", f"--junitxml={junit_xml_path}", "-q"]
        try:
            p = subprocess.run(
                cmd,
                cwd=str(_REPO_ROOT),
                capture_output=True,
                text=True,
                timeout=timeout_seconds,
            )
        except subprocess.TimeoutExpired:
            return 124, f"Pytest execution timed out after {timeout_seconds} seconds."
        return p.returncode, p.stdout + "\n" + p.stderr

    def run_playwright(self, json_report_path: Path) -> Tuple[int, str]:
        """Runs Playwright E2E suite with JSON reporter."""
        try:
            timeout_seconds = _get_orchestration_timeout_seconds()
        except ValueError as exc:
            return 1, f"Execution policy rejected: {exc}"
        json_report_path.parent.mkdir(parents=True, exist_ok=True)
        json_report_path.unlink(missing_ok=True)
        cmd = ["node", str(_REPO_ROOT / "node_modules" / "playwright" / "cli.js"), "test"]
        env = os.environ.copy()
        env.pop("BASE_URL", None)
        env["PLAYWRIGHT_JSON_OUTPUT_FILE"] = str(json_report_path.resolve())
        try:
            p = run_with_process_tree_timeout(
                cmd,
                cwd=str(_REPO_ROOT),
                env=env,
                timeout=timeout_seconds,
            )
        except subprocess.TimeoutExpired:
            json_report_path.unlink(missing_ok=True)
            return 124, f"Playwright execution timed out after {timeout_seconds} seconds."

        return p.returncode, p.stdout + "\n" + p.stderr


class SecurityAuditAgent:
    """Runs the payload pattern check (text matching only: no HTTP requests, no compliance assessment)."""

    @staticmethod
    def _not_evaluated(start: float, exit_code: int, output: str) -> Dict[str, Any]:
        """No readable report: nothing is known about the findings, so none are counted."""
        return {
            "status": "NOT_EVALUATED",
            "elapsed_ms": (time.perf_counter() - start) * 1000,
            "exit_code": exit_code,
            "compliance_rate": None,
            "vulnerabilities": None,
            "output": output,
        }

    def run(self, json_output_path: Path) -> Dict[str, Any]:
        from security_scanner import read_scan_report

        start = time.perf_counter()
        json_output_path.parent.mkdir(parents=True, exist_ok=True)
        # Never reuse the report of an earlier run.
        json_output_path.unlink(missing_ok=True)
        py_exe = _get_python_executable()

        try:
            timeout_seconds = _get_orchestration_timeout_seconds()
        except ValueError as exc:
            return self._not_evaluated(start, 1, f"Execution policy rejected: {exc}")
        cmd = [
            py_exe,
            str(_REPO_ROOT / "qa-engine" / "security_scanner.py"),
            "--mode",
            "gate",
            "--output-json",
            str(json_output_path),
        ]
        try:
            p = subprocess.run(
                cmd,
                cwd=str(_REPO_ROOT),
                capture_output=True,
                text=True,
                timeout=timeout_seconds,
            )
        except subprocess.TimeoutExpired:
            return self._not_evaluated(start, 124, f"Security scan timed out after {timeout_seconds} seconds.")
        report = read_scan_report(json_output_path, p.returncode)
        if report is None:
            logger.warning("No readable payload pattern report at %s", json_output_path)
            return self._not_evaluated(start, p.returncode, p.stdout)

        findings = report["vulnerabilities_count"]
        return {
            "status": "PASSED" if p.returncode == 0 and findings == 0 else "FAILED",
            "elapsed_ms": (time.perf_counter() - start) * 1000,
            "exit_code": p.returncode,
            "compliance_rate": report.get("compliance_rate"),
            "vulnerabilities": findings,
            "output": p.stdout,
        }


class AutonomousRepairAgent:
    """Runs the template patch check for one defect. The stored patch is never applied."""

    MAX_ATTEMPTS = 3

    def remediate_defect(self, defect_id: str, context: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        from remediation import execute_remediation_workflow

        start = time.perf_counter()
        attempts = 0
        last_result = None

        while attempts < self.MAX_ATTEMPTS:
            attempts += 1
            result = execute_remediation_workflow(defect_id=defect_id, context=context, run_regression=True)
            last_result = result
            # Only a failed regression run is worth repeating; every other answer is final.
            if result.status != "REJECTED_REGRESSION_FAILURE":
                break

        elapsed = (time.perf_counter() - start) * 1000
        success = last_result and last_result.status == "VERIFIED_SUCCESS"

        return {
            "defect_id": defect_id,
            "attempts": attempts,
            "success": success,
            "elapsed_ms": elapsed,
            "status": "VERIFIED_SUCCESS" if success else "UNRESOLVED_BLOCKER",
            "resolution_details": last_result.resolution_details if last_result else "No result",
        }


class ReleaseGovernanceAgent:
    """Enforces multi-signal policy gate and synthesizes GO/NO-GO release report."""

    def evaluate(
        self,
        total_tests: int,
        passed_tests: int,
        failed_tests: int,
        critical_defects: int,
        security_findings: Optional[int],  # None: the pattern check was not evaluated
        rag: RagMeasurement,
        policy_name: str = "PRODUCTION_STRICT",
    ) -> QualityGateResult:
        gate_input = QualityGateInput(
            total_tests=total_tests,
            passed_tests=passed_tests,
            failed_tests=failed_tests,
            critical_defects=critical_defects,
            contract_failures=0,
            security_vulnerabilities=security_findings or 0,
        )
        pol = PRESET_POLICIES.get(policy_name, PRESET_POLICIES["PRODUCTION_STRICT"])
        result = evaluate_gate_with_rag(gate_input, pol, rag)
        if security_findings is None:
            result.violations.append("Payload pattern check not evaluated: no readable report")
            result.passed = False
            result.status = "FAILED"
        return result


class MasterOrchestrator:
    """Runs the scripted pipeline steps in order and reports what each one measured."""

    def __init__(self):
        self.discovery = DiscoveryAgent()
        self.planning = PlanningAgent()
        self.execution = ExecutionAgent()
        self.security = SecurityAuditAgent()
        self.repair = AutonomousRepairAgent()
        self.governance = ReleaseGovernanceAgent()
        self.evidence_engine = EvidenceEngine()

    async def execute_autonomous_loop(
        self, run_e2e: bool = False, policy_name: str = "PRODUCTION_STRICT", target_defect: Optional[str] = None
    ) -> AutonomousRunReport:
        start_time = time.perf_counter()
        run_id = f"RUN-AUTO-{datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S')}"
        phases: List[LoopPhaseResult] = []

        # 1. DISCOVER
        disc_res = self.discovery.run()
        phases.append(
            LoopPhaseResult(
                phase_name="DISCOVER",
                status=disc_res["status"],
                duration_ms=disc_res["elapsed_ms"],
                details=disc_res,
                errors=[disc_res["error"]] if "error" in disc_res else [],
            )
        )

        # 2. PLAN
        plan_res = self.planning.run()
        phases.append(
            LoopPhaseResult(
                phase_name="PLAN", status=plan_res["status"], duration_ms=plan_res["elapsed_ms"], details=plan_res
            )
        )

        # 3. EXECUTE PYTEST
        regression_revision = get_current_git_sha()
        junit_xml = _REPO_ROOT / "test-results" / "autonomous-pytest.xml"
        p3_start = time.perf_counter()
        ret_code, py_out = self.execution.run_pytest(junit_xml)
        p3_elapsed = (time.perf_counter() - p3_start) * 1000

        pytest_records = self.evidence_engine.parse_junit_xml(junit_xml)
        phases.append(
            LoopPhaseResult(
                phase_name="EXECUTE_PYTEST",
                status="PASSED" if ret_code == 0 else "FAILED",
                duration_ms=p3_elapsed,
                details={"tests_parsed": len(pytest_records), "exit_code": ret_code},
            )
        )

        all_records = list(pytest_records)
        required_runs_passed = ret_code == 0 and bool(pytest_records)

        # 4. EXECUTE PLAYWRIGHT (if requested)
        if run_e2e:
            pw_json = _REPO_ROOT / "test-results" / "autonomous-playwright.json"
            p4_start = time.perf_counter()
            pw_code, pw_out = self.execution.run_playwright(pw_json)
            p4_elapsed = (time.perf_counter() - p4_start) * 1000
            pw_records = self.evidence_engine.parse_playwright_json(pw_json)
            all_records.extend(pw_records)
            required_runs_passed &= pw_code == 0 and bool(pw_records)
            phases.append(
                LoopPhaseResult(
                    phase_name="EXECUTE_PLAYWRIGHT",
                    status="PASSED" if pw_code == 0 else "FAILED",
                    duration_ms=p4_elapsed,
                    details={"tests_parsed": len(pw_records), "exit_code": pw_code},
                )
            )

        # 5. COLLECT EVIDENCE
        p5_start = time.perf_counter()
        execution_complete = (
            run_e2e
            and required_runs_passed
            and regression_revision == get_current_git_sha()
            and all(record.status == "PASS" and record.commit_sha == regression_revision for record in all_records)
        )
        run_summary = self.evidence_engine.save_run_summary(
            all_records,
            run_id=run_id,
            execution_complete=execution_complete,
            tested_revision=regression_revision if execution_complete else None,
        )
        p5_elapsed = (time.perf_counter() - p5_start) * 1000
        phases.append(
            LoopPhaseResult(
                phase_name="COLLECT_EVIDENCE",
                status="PASSED",
                duration_ms=p5_elapsed,
                details={"total_evidence_records": run_summary.total_tests, "pass_rate": run_summary.pass_rate},
            )
        )

        # 6. SECURITY AUDIT
        sec_json = _REPO_ROOT / "test-results" / "autonomous-security.json"
        sec_res = self.security.run(sec_json)
        phases.append(
            LoopPhaseResult(
                phase_name="SECURITY_AUDIT",
                status=sec_res["status"],
                duration_ms=sec_res["elapsed_ms"],
                details=sec_res,
            )
        )

        # 7. TEMPLATE PATCH CHECK (only when a target defect is given)
        # The stored patch is never applied, so no defect is fixed here.
        defects_fixed = 0
        defects_found = run_summary.failed_tests
        remaining_defects = run_summary.failed_tests
        if target_defect:
            repair_res = self.repair.remediate_defect(target_defect)
            phases.append(
                LoopPhaseResult(
                    phase_name="AUTONOMOUS_REPAIR",
                    status="PASSED" if repair_res["success"] else "FAILED",
                    duration_ms=repair_res["elapsed_ms"],
                    details=repair_res,
                )
            )

        # 8. QUALITY GATE EVALUATION
        p8_start = time.perf_counter()
        rag = read_rag_measurement(_REPO_ROOT, regression_revision)
        gate_res = self.governance.evaluate(
            total_tests=run_summary.total_tests,
            passed_tests=run_summary.passed_tests,
            failed_tests=run_summary.failed_tests,
            critical_defects=remaining_defects,
            security_findings=None if sec_res["status"] == "NOT_EVALUATED" else sec_res.get("vulnerabilities", 0),
            rag=rag,
            policy_name=policy_name,
        )
        p8_elapsed = (time.perf_counter() - p8_start) * 1000
        phases.append(
            LoopPhaseResult(
                phase_name="QUALITY_GATE",
                status="PASSED" if gate_res.status == "PASSED" else "FAILED",
                duration_ms=p8_elapsed,
                details={
                    "policy": policy_name,
                    "status": gate_res.status,
                    "violations": gate_res.violations,
                    "rag_evaluation": rag.summary(),
                },
            )
        )

        total_duration = time.perf_counter() - start_time

        # Determine overall release status
        if not required_runs_passed or run_summary.skipped_tests:
            overall_status = "NOT_READY"
        elif (
            execution_complete
            and disc_res["status"] == "PASSED"
            and gate_res.status == "PASSED"
            and sec_res["status"] == "PASSED"
        ):
            overall_status = "PRODUCTION_READY"
        elif run_summary.passed_tests > 0 and sec_res["status"] == "PASSED":
            overall_status = "CONDITIONAL"
        else:
            overall_status = "NOT_READY"

        return AutonomousRunReport(
            run_id=run_id,
            timestamp=datetime.now(timezone.utc).isoformat(),
            overall_status=overall_status,
            total_duration_sec=round(total_duration, 2),
            phases=phases,
            total_capabilities=disc_res["total_capabilities"],
            executed_tests=run_summary.total_tests,
            passed_tests=run_summary.passed_tests,
            failed_tests=run_summary.failed_tests,
            security_status=sec_res["status"],
            quality_gate_status=gate_res.status,
            defects_found=defects_found,
            defects_fixed=defects_fixed,
            remaining_defects=remaining_defects,
            evidence_run_id=run_id,
        )

    def run_autonomous_loop(
        self,
        policy_name: str = "PRODUCTION_STRICT",
        filter_domain: Optional[str] = None,
        target_defect: Optional[str] = None,
        include_ui: bool = False,
    ) -> AutonomousRunReport:
        """Synchronous wrapper for execution in synchronous contexts like REST routers."""
        return asyncio.run(
            self.execute_autonomous_loop(
                run_e2e=include_ui,
                policy_name=policy_name,
                target_defect=target_defect,
            )
        )


MasterAgentOrchestrator = MasterOrchestrator


async def main():
    parser = argparse.ArgumentParser(description="QA Intelligence Hub scripted pipeline runner")
    parser.add_argument("--goal", help="Run the scripted task list of a goal (e.g., GOAL-AUTO-001)")
    parser.add_argument("--e2e", action="store_true", help="Include Playwright E2E suite")
    parser.add_argument("--policy", default="PRODUCTION_STRICT", help="Quality Gate policy tier")
    parser.add_argument("--remediate", help="Defect ID for the template patch check (DEF-001 through DEF-005)")
    parser.add_argument("--json", action="store_true", help="Output full report as JSON")
    args = parser.parse_args()

    if args.goal:
        from autonomous.factory import AutonomousExecutionEngine

        engine = AutonomousExecutionEngine()
        goal_rep = engine.run_goal(goal_id=args.goal)
        if args.json:
            print(json.dumps(goal_rep.to_dict(), indent=2))
        else:
            print("\n=======================================================")
            print(">> SCRIPTED PIPELINE RUNNER: GOAL REPORT")
            print("=======================================================")
            print(f"Goal ID:                {goal_rep.goal_id}")
            print(f"Objective:              {goal_rep.objective}")
            print(f"Run ID:                 {goal_rep.run_id}")
            print(f"Final Verdict:          {goal_rep.verdict}")
            print(f"Lifecycle State:        {goal_rep.lifecycle_state}")
            print(f"Progress:               {goal_rep.progress_pct}%")
            print(f"Total Duration:         {goal_rep.total_duration_sec}s")
            print(f"Tasks Completed:        {goal_rep.completed_tasks}/{goal_rep.total_tasks}")
            print(f"Criteria Satisfied:     {goal_rep.acceptance_criteria_met}/{goal_rep.total_acceptance_criteria}")
            print(f"Retries Performed:      {goal_rep.retries_performed}")
            print(f"Total Capabilities:     {goal_rep.test_count}")
            print(f"Security Status:        {goal_rep.security_status}")
            print(f"Quality Gate Status:    {goal_rep.quality_gate_status}")
            print("-------------------------------------------------------")
            print("Task Execution Breakdown:")
            for ts in goal_rep.task_summaries:
                icon = "[PASS]" if ts["status"] == "PASSED" else f"[{ts['status']}]"
                print(f"  {icon:<8} {ts['task_id']:<24} {ts['agent_id']:<18} ({ts['name']})")
            print("=======================================================\n")
        return

    orchestrator = MasterOrchestrator()
    report = await orchestrator.execute_autonomous_loop(
        run_e2e=args.e2e, policy_name=args.policy, target_defect=args.remediate
    )

    if args.json:
        print(json.dumps(asdict(report), indent=2))
    else:
        print("\n=======================================================")
        print(">> SCRIPTED PIPELINE RUNNER REPORT")
        print("=======================================================")
        print(f"Run ID:                 {report.run_id}")
        print(f"Overall Status:         {report.overall_status}")
        print(f"Total Duration:         {report.total_duration_sec}s")
        print(f"Total Capabilities:     {report.total_capabilities}")
        print(f"Executed Tests:         {report.executed_tests}")
        print(f"Passed Tests:           {report.passed_tests}")
        print(f"Failed Tests:           {report.failed_tests}")
        print(f"Payload Pattern Check:  {report.security_status}")
        print(f"Quality Gate Status:    {report.quality_gate_status}")
        print("-------------------------------------------------------")
        print("Phases Executed:")
        for p in report.phases:
            icon = "[PASS]" if p.status == "PASSED" else "[FAIL]"
            print(f"  {icon:<6} {p.phase_name:<20} {p.status:<8} ({p.duration_ms:.1f}ms)")
            for error in p.errors:
                print(f"         {error}")
        print("=======================================================\n")


if __name__ == "__main__":
    asyncio.run(main())
