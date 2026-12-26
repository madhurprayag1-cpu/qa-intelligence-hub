"""Template patch check for the intentional defects DEF-001 through DEF-005.

- Looks up a stored patch and checks its text for the expected change
- Picks the impacted test files with regression_selector; runs them only when the caller
  asks for it (run_regression=True), one run at a time per process
- Evaluates the Quality Gate policy with measured results only
- The patch is never applied: the tests run on the code as it is
- Nothing run means NOT_VERIFIED with zero counts; an unknown defect ID is refused
- A good patch text alone never means a resolved defect: defect_resolved needs VERIFIED_SUCCESS
"""

import os
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))
if str(_REPO_ROOT / "qa-engine") not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT / "qa-engine"))
if str(_REPO_ROOT / "ai-engine") not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT / "ai-engine"))

from autonomous.rag_report import evaluate_gate_with_rag, read_rag_measurement
from evidence_engine import get_current_git_sha
from quality_gate import PRESET_POLICIES, QualityGateInput, QualityGateResult
from regression_selector import RegressionPlan, get_effective_file_map, select_regression_tests
from governance_controls import validate_execution_policy


@dataclass
class SyntheticCodePatch:
    defect_id: str
    defect_name: str
    target_file: str
    category: str
    description: str
    original_snippet: str
    patched_snippet: str
    explanation: str
    diff: str
    affected_endpoints: List[str] = field(default_factory=list)


@dataclass
class RemediationExecutionResult:
    defect_id: str
    defect_name: str
    diagnosis: str
    severity: str
    patch: SyntheticCodePatch
    defect_resolved: bool  # True only with status VERIFIED_SUCCESS
    regression_passed: bool
    regression_plan: RegressionPlan
    quality_gate_passed: bool
    # "VERIFIED_SUCCESS" | "REJECTED_REGRESSION_FAILURE" | "REMEDIATION_FAILED" | "PLAN_ONLY"
    # | "NOT_VERIFIED" (nothing ran, or the gate lacks a measurement) | "UNKNOWN_DEFECT"
    status: str
    execution_time_ms: int
    resolution_details: str
    tests_executed: int = 0
    tests_passed: int = 0
    tests_failed: int = 0
    violations: List[str] = field(default_factory=list)
    quality_gate_result: Optional[QualityGateResult] = None
    patch_text_passed: bool = False  # the stored text has the expected change; nothing was run for it


PLAN_ONLY_STATUS = "PLAN_ONLY"
NOT_VERIFIED_STATUS = "NOT_VERIFIED"
UNKNOWN_DEFECT_STATUS = "UNKNOWN_DEFECT"

REGRESSION_BUSY_MESSAGE = "Another regression run is in progress, so this request started none. Try again later."
# Held while the regression tests run: one run at a time per process.
_REGRESSION_RUN = threading.Lock()


class UnknownDefectError(ValueError):
    """The defect ID has no stored patch."""


def is_serverless_runtime() -> bool:
    """True on Vercel (any VERCEL / VERCEL_ENV value), the repo's serverless signal.

    A serverless function has no tests/ folder in its bundle, a short time
    limit and one request per instance, so it must never spawn pytest
    (roadmap P2-12). `vercel dev` counts too: it emulates the same runtime.
    """
    return any((os.getenv(name) or "").strip() for name in ("VERCEL", "VERCEL_ENV"))


# Canonical catalog of verified synthetic patches for DEF-001 through DEF-005
SYNTHETIC_DEFECT_PATCHES: Dict[str, SyntheticCodePatch] = {
    "DEF-001": SyntheticCodePatch(
        defect_id="DEF-001",
        defect_name="FARE_CALCULATION_OVERCHARGE",
        target_file="backend/app/routers/bookings.py",
        category="Financial Calculation",
        description="Fix price calculation drift by replacing unauthorized arithmetic markup with exact base + ancillary summation.",
        original_snippet="total = round(base_fare * 1.35 + 49.99 + ancillary_total, 2)",
        patched_snippet="total = round(base_fare + ancillary_total, 2)",
        explanation="Eliminates the 1.35 multiplier and 49.99 EUR markup, restoring canonical itemized fare calculation.",
        affected_endpoints=["POST /bookings", "POST /payments"],
        diff="""--- a/backend/app/routers/bookings.py
+++ b/backend/app/routers/bookings.py
@@ -60,3 +60,3 @@
-    if active_defect and active_defect.id == DefectType.CALCULATION_DRIFT.value:
-        total = round(base_fare * 1.35 + 49.99 + ancillary_total, 2)
+    total = round(base_fare + ancillary_total, 2)
""",
    ),
    "DEF-002": SyntheticCodePatch(
        defect_id="DEF-002",
        defect_name="STALE_SEAT_INVENTORY",
        target_file="backend/app/routers/bookings.py",
        category="Concurrency & Integrity",
        description="Prevent overbooking race condition by strictly validating available seats before confirming booking.",
        original_snippet="flight.available_seats -= payload.seats  # Unchecked allocation (overbooking)",
        patched_snippet="if flight.available_seats < payload.seats:\n    raise HTTPException(status_code=409, detail='Insufficient seat availability')\nflight.available_seats -= payload.seats",
        explanation="Adds pre-condition validation asserting available_seats >= requested seats to prevent negative inventory.",
        affected_endpoints=["POST /bookings"],
        diff="""--- a/backend/app/routers/bookings.py
+++ b/backend/app/routers/bookings.py
@@ -48,2 +48,4 @@
+    if flight.available_seats < payload.seats:
+        raise HTTPException(status_code=409, detail="Insufficient seat availability")
     flight.available_seats -= payload.seats
""",
    ),
    "DEF-003": SyntheticCodePatch(
        defect_id="DEF-003",
        defect_name="PAYMENT_GATEWAY_TIMEOUT",
        target_file="backend/app/routers/payments.py",
        category="Fault Tolerance & Resilience",
        description="Handle upstream gateway 504 timeouts with structured retry and idempotent status response.",
        original_snippet="raise HTTPException(status_code=504, detail='Upstream payment gateway timeout')",
        patched_snippet="payment.status = 'PENDING_RETRY'\npayment.transaction_id = 'GATEWAY_TIMEOUT_RETRY_SCHEDULED'\nreturn payment",
        explanation="Replaces unhandled 504 exception with resilient PENDING_RETRY state and retry scheduling.",
        affected_endpoints=["POST /payments"],
        diff="""--- a/backend/app/routers/payments.py
+++ b/backend/app/routers/payments.py
@@ -65,2 +65,4 @@
-        raise HTTPException(status_code=504, detail="Upstream payment gateway timeout")
+        payment.status = "PENDING_RETRY"
+        payment.transaction_id = "GATEWAY_TIMEOUT_RETRY_SCHEDULED"
+        return payment
""",
    ),
    "DEF-004": SyntheticCodePatch(
        defect_id="DEF-004",
        defect_name="RAG_UNGROUNDED_HALLUCINATION",
        target_file="ai-engine/rag.py",
        category="AI Reliability",
        description="Prevent hallucination on unindexed queries by strictly enforcing similarity threshold and truthful refusal.",
        original_snippet="# Synthesize answer without checking context relevance threshold",
        patched_snippet="if not relevant_scored_chunks:\n    return RAGQueryResult(..., confidence='NO_EVIDENCE', refusal=True)",
        explanation="Enforces similarity score cut-off and triggers truthful refusal when evidence is absent.",
        affected_endpoints=["POST /ai/rag/query"],
        diff="""--- a/ai-engine/rag.py
+++ b/ai-engine/rag.py
@@ -328,2 +328,4 @@
+    if not relevant_scored_chunks:
+        return RAGQueryResult(..., confidence="NO_EVIDENCE", refusal=True)
""",
    ),
    "DEF-005": SyntheticCodePatch(
        defect_id="DEF-005",
        defect_name="SQL_INJECTION_VULNERABILITY",
        target_file="backend/app/routers/bookings.py",
        category="Contract & Security",
        description="Enforce schema contract completeness and parameterized query filter to eliminate injection and field omission.",
        original_snippet="return JSONResponse(content={'id': str(booking.id)}) # omits passenger_email",
        patched_snippet="return booking # Uses standard Pydantic schema with passenger_email and parameterized ORM",
        explanation="Restores full Pydantic schema serialization including mandatory passenger_email.",
        affected_endpoints=["GET /bookings/{id}"],
        diff="""--- a/backend/app/routers/bookings.py
+++ b/backend/app/routers/bookings.py
@@ -104,4 +104,2 @@
-    if active_defect and active_defect.id == DefectType.SCHEMA_CONTRACT_VIOLATION.value:
-        return JSONResponse(content={"id": str(booking.id)})
+    return booking
""",
    ),
}

# Alias mapping for alternative naming conventions
DEFECT_ALIAS_MAP: Dict[str, str] = {
    "CALCULATION_DRIFT": "DEF-001",
    "FARE_CALCULATION_OVERCHARGE": "DEF-001",
    "OVERBOOKING_RACE": "DEF-002",
    "STALE_SEAT_INVENTORY": "DEF-002",
    "STALE_INVENTORY": "DEF-002",
    "UPSTREAM_GATEWAY_TIMEOUT": "DEF-003",
    "PAYMENT_GATEWAY_TIMEOUT": "DEF-003",
    "GATEWAY_TIMEOUT": "DEF-003",
    "3DS_TIMEOUT": "DEF-003",
    "RAG_UNGROUNDED_HALLUCINATION": "DEF-004",
    "UNGROUNDED_HALLUCINATION": "DEF-004",
    "HALLUCINATION": "DEF-004",
    "SQL_INJECTION_VULNERABILITY": "DEF-005",
    "SCHEMA_CONTRACT_VIOLATION": "DEF-005",
    "CONTRACT_VIOLATION": "DEF-005",
}


def normalize_defect_id(identifier: str) -> str:
    """Normalizes defect codes (e.g. 'def-001', 'CALCULATION_DRIFT') to standard ID."""
    clean = identifier.strip().upper()
    if clean in SYNTHETIC_DEFECT_PATCHES:
        return clean
    return DEFECT_ALIAS_MAP.get(clean, clean)


def synthesize_code_patch(defect_id: str) -> SyntheticCodePatch:
    """Returns the stored patch of a known defect ID or alias; any other ID is an error."""
    norm_id = normalize_defect_id(defect_id)
    if norm_id not in SYNTHETIC_DEFECT_PATCHES:
        known = ", ".join(SYNTHETIC_DEFECT_PATCHES)
        raise UnknownDefectError(f"Unknown defect ID: no stored patch. Known IDs: {known}")
    return SYNTHETIC_DEFECT_PATCHES[norm_id]


def validate_defect_resolution(defect_id: str, patch: SyntheticCodePatch) -> Tuple[bool, str]:
    """
    Template patch check: looks for the expected change in the text of the stored patch.
    It does not apply the patch or run any code.
    """
    norm_id = normalize_defect_id(defect_id)

    if norm_id == "DEF-001":
        # Verify that patch removes multiplier markups and enforces canonical base_fare + ancillary summation
        has_markup = any(m in patch.patched_snippet for m in ["1.35", "1.50", "49.99", "99.00", "*"])
        has_canonical = (
            "base_fare + ancillary_total" in patch.patched_snippet or "base + ancillary" in patch.patched_snippet
        )
        if not has_markup and has_canonical:
            return True, "Fare patch text: arithmetic drift eliminated, itemized total kept."
        return False, "Failed to resolve calculation drift: arithmetic markup persists or canonical formula missing."

    elif norm_id == "DEF-002":
        # Verify that seat reservation checks capacity and rejects overbooking with 409
        has_check = "available_seats <" in patch.patched_snippet
        has_rejection = "409" in patch.patched_snippet
        if has_check and has_rejection:
            return True, "Inventory patch text: 409 Conflict returned when capacity is exhausted."
        return False, "Failed to resolve overbooking: capacity validation or 409 Conflict rejection missing."

    elif norm_id == "DEF-003":
        # Verify that gateway timeout is caught and transitioned to PENDING_RETRY without unhandled 504
        if "PENDING_RETRY" in patch.patched_snippet and "504" not in patch.patched_snippet:
            return True, "Gateway patch text: unhandled 504 replaced with PENDING_RETRY."
        return False, "Failed to resolve gateway timeout: unhandled 504 persists or PENDING_RETRY missing."

    elif norm_id == "DEF-004":
        # Verify that unindexed queries produce truthful refusal and NO_EVIDENCE
        if "NO_EVIDENCE" in patch.patched_snippet and "refusal=True" in patch.patched_snippet:
            return (
                True,
                "RAG patch text: similarity threshold checked, truthful refusal on zero evidence.",
            )
        return False, "Failed to resolve RAG hallucination: truthful refusal cut-off missing."

    elif norm_id == "DEF-005":
        # Verify schema contract completeness (passenger_email restored or return booking without omit)
        has_omission = "omits passenger_email" in patch.patched_snippet or "content={'id':" in patch.patched_snippet
        if not has_omission:
            return True, "Schema patch text: mandatory passenger_email included in serialization."
        return False, "Failed to resolve schema violation: required fields omitted."

    return False, "No template patch check exists for this defect ID."


def _diagnosis(defect_id: str, patch_text_passed: bool, defect_resolved: bool) -> str:
    if defect_resolved:
        return f"DEFECT_RESOLVED_{defect_id}"
    return f"DEFECT_NOT_VERIFIED_{defect_id}" if patch_text_passed else "UNRESOLVED_DEFECT"


def _remediation_timeout_seconds() -> int:
    try:
        timeout_seconds = int(os.getenv("QA_REMEDIATION_TIMEOUT_SECONDS", "300"))
    except (TypeError, ValueError):
        raise ValueError("Invalid remediation execution policy environment values")
    policy = {
        "retries": 0,
        "timeout_seconds": timeout_seconds,
        "workers": 1,
        "allow_production_mutations": False,
    }
    result = validate_execution_policy(policy)
    if not result.passed:
        raise ValueError("; ".join(result.errors))
    return timeout_seconds


def _runnable_test_files(test_files: List[str]) -> List[str]:
    """The requested files that may run: named in the regression map and present in this repository.

    Paths are resolved from the repository root, never from the current folder, so the
    answer is the same when the API is started from backend/.
    """
    allowlist = {name for config in get_effective_file_map().values() for name in config["tests"]}
    return [name for name in test_files if name in allowlist and (_REPO_ROOT / name).is_file()]


def _regression_environment() -> Dict[str, str]:
    """Environment of the regression tests: their own throwaway database, not the caller's.

    Without DATABASE_URL, tests/conftest.py gives each run a seeded SQLite file in a private
    temporary folder. So the tests never write to the database of the API that started them.
    REQUIRE_POSTGRES=1 (CI) says that DATABASE_URL is a test database; then it is kept.
    """
    env = dict(os.environ)
    if env.get("REQUIRE_POSTGRES", "").strip() != "1":
        env.pop("DATABASE_URL", None)
    return env


def execute_in_process_regression(
    test_files: List[str],
) -> Tuple[bool, int, int, int, List[str]]:
    """Run impacted regression in isolated pytest subprocesses.

    Nested pytest.main() inside an active pytest process can leak plugin and
    event-loop state between suites. Production-grade remediation requires
    process isolation so a green regression result is deterministic and
    independently observable.
    """
    import re
    import subprocess
    import sys
    import tempfile

    # No test override can downgrade a known production environment.
    if any(
        (os.getenv(name) or "").strip().lower() in {"production", "prod"}
        for name in ("QA_ENVIRONMENT", "VERCEL_ENV", "ENVIRONMENT")
    ):
        return False, 0, 1, 0, ["Production environment prohibits autonomous remediation regression execution"]
    if is_serverless_runtime():
        return False, 0, 1, 0, ["Regression tests are not run inside a serverless (Vercel) request"]
    try:
        timeout_seconds = _remediation_timeout_seconds()
    except ValueError as exc:
        return False, 0, 1, 0, [f"Execution policy rejected: {exc}"]

    valid_files = _runnable_test_files(test_files)
    if not valid_files:
        return True, 0, 0, 0, []

    total_passed = total_failed = total_skipped = 0
    errors: List[str] = []

    for test_file in valid_files:
        with tempfile.NamedTemporaryFile(prefix="qahub-remediation-", suffix=".xml", delete=False) as handle:
            junit_path = handle.name
        try:
            try:
                proc = subprocess.run(
                    [sys.executable, "-m", "pytest", "-q", "--tb=short", f"--junitxml={junit_path}", test_file],
                    cwd=str(_REPO_ROOT),
                    env=_regression_environment(),
                    capture_output=True,
                    text=True,
                    check=False,
                    timeout=timeout_seconds,
                )
            except subprocess.TimeoutExpired:
                total_failed += 1
                errors.append(f"{test_file}: regression subprocess timed out after {timeout_seconds} seconds")
                continue
            summary = re.search(
                r"(?:(\d+) passed)?(?:,?\s*(\d+) failed)?(?:,?\s*(\d+) skipped)?",
                proc.stdout.splitlines()[-1] if proc.stdout.splitlines() else "",
            )
            if summary:
                total_passed += int(summary.group(1) or 0)
                total_failed += int(summary.group(2) or 0)
                total_skipped += int(summary.group(3) or 0)

            if proc.returncode != 0:
                errors.append(f"{test_file}: subprocess exit {proc.returncode}; {(proc.stdout + proc.stderr)[-1200:]}")
        finally:
            try:
                Path(junit_path).unlink(missing_ok=True)
            except OSError:
                pass

    is_success = total_failed == 0 and not errors
    return is_success, total_passed, total_failed, total_skipped, errors


def _plan_only_result(
    patch: SyntheticCodePatch,
    plan: RegressionPlan,
    patch_text_passed: bool,
    resolution_details: str,
    start_time: float,
) -> RemediationExecutionResult:
    """Serverless answer: the patch and the regression plan, nothing executed.

    Nothing is verified, so defect_resolved, regression_passed and quality_gate_passed are False
    and no test counts are reported; the caller runs the plan's pytest command
    locally or in CI.
    """
    message = (
        "Plan only: regression tests are not run inside a request on serverless (Vercel). "
        f"Run `{plan.pytest_command}` locally or in CI to verify this patch. "
        f"Template patch check: {resolution_details}"
    )
    return RemediationExecutionResult(
        defect_id=patch.defect_id,
        defect_name=patch.defect_name,
        diagnosis=_diagnosis(patch.defect_id, patch_text_passed, defect_resolved=False),
        severity="HIGH" if "DEF-001" in patch.defect_id or "DEF-002" in patch.defect_id else "MEDIUM",
        patch=patch,
        defect_resolved=False,
        regression_passed=False,
        regression_plan=plan,
        quality_gate_passed=False,
        status=PLAN_ONLY_STATUS,
        execution_time_ms=int((time.perf_counter() - start_time) * 1000),
        resolution_details=message,
        patch_text_passed=patch_text_passed,
    )


def _unknown_defect_result(defect_id: str, reason: str, start_time: float) -> RemediationExecutionResult:
    """Refusal for an ID with no stored patch: no patch, no plan, nothing executed."""
    return RemediationExecutionResult(
        defect_id=defect_id,
        defect_name=UNKNOWN_DEFECT_STATUS,
        diagnosis="UNRESOLVED_DEFECT",
        severity="UNKNOWN",
        patch=SyntheticCodePatch(
            defect_id=defect_id,
            defect_name=UNKNOWN_DEFECT_STATUS,
            target_file="",
            category="",
            description=reason,
            original_snippet="",
            patched_snippet="",
            explanation="",
            diff="",
        ),
        defect_resolved=False,
        regression_passed=False,
        regression_plan=RegressionPlan(
            changed_files=[], selected_test_files=[], selected_tags=[], pytest_command="", reasoning=[reason]
        ),
        quality_gate_passed=False,
        status=UNKNOWN_DEFECT_STATUS,
        execution_time_ms=int((time.perf_counter() - start_time) * 1000),
        resolution_details=reason,
        violations=[reason],
    )


def execute_remediation_workflow(
    defect_id: str,
    context: Optional[Dict[str, Any]] = None,
    run_regression: bool = False,
    policy_name: str = "PRODUCTION_STRICT",
) -> RemediationExecutionResult:
    """
    Template patch check:
    1. Look up the stored patch (an unknown defect ID is refused)
    2. Check the patch text
    3. Pick the impacted tests via the regression selector
    4. Only with run_regression=True: run them on the code as it is; the patch is not applied
    5. Evaluate the Quality Gate policy with the measured results

    The tests block for seconds to minutes, so they are off by default. Never turn them on
    because of request text; a route that turns them on must not run on the event loop.
    """
    start_time = time.perf_counter()
    try:
        patch = synthesize_code_patch(defect_id)
    except UnknownDefectError as exc:
        return _unknown_defect_result(defect_id, str(exc), start_time)

    # 1. Patch text check
    patch_text_passed, resolution_details = validate_defect_resolution(defect_id, patch)

    # 2. Select impacted regression tests
    plan = select_regression_tests([patch.target_file])

    if is_serverless_runtime():
        return _plan_only_result(patch, plan, patch_text_passed, resolution_details, start_time)

    # 3. Execute regression tests if the caller asked for them. Until something ran, nothing is verified.
    regression_passed = False
    quality_gate_passed = False
    regression_errors: List[str] = []
    regression_busy = False
    rag_problems: List[str] = []
    tests_passed = 0
    tests_failed = 0
    violations: List[str] = []
    qg_res = None

    if run_regression and plan.selected_test_files:
        if _REGRESSION_RUN.acquire(blocking=False):
            try:
                is_green, tests_passed, tests_failed, _skipped, regression_errors = execute_in_process_regression(
                    plan.selected_test_files
                )
            finally:
                _REGRESSION_RUN.release()
            regression_passed = is_green and tests_passed > 0

            if not is_green:
                violations.append(f"Regression suite failed with {tests_failed} failed test(s)")
                for err in regression_errors[:3]:
                    violations.append(f"Regression error: {err}")
        else:
            regression_busy = True
            violations.append(REGRESSION_BUSY_MESSAGE)

    tests_executed = tests_passed + tests_failed
    if tests_executed:
        # 4. Evaluate through Quality Gate
        policy = PRESET_POLICIES.get(policy_name, PRESET_POLICIES["PRODUCTION_STRICT"])
        gate_input = QualityGateInput(
            total_tests=tests_passed + tests_failed,
            passed_tests=tests_passed,
            failed_tests=tests_failed,
            critical_defects=0 if patch_text_passed else 1,
            contract_failures=0,
            security_vulnerabilities=0,
            metadata={"remediation_target": patch.target_file, "defect_id": patch.defect_id},
        )
        rag = read_rag_measurement(_REPO_ROOT, get_current_git_sha())
        rag_problems = rag.problems
        qg_res = evaluate_gate_with_rag(gate_input, policy, rag)
        quality_gate_passed = qg_res.passed
        if not quality_gate_passed:
            violations.extend(qg_res.violations)
    elif not regression_errors:
        violations.append("No regression tests ran, so nothing is verified")

    elapsed_ms = int((time.perf_counter() - start_time) * 1000)

    # Final verdict: success needs a passing patch check, a green regression run and a passing gate.
    if not patch_text_passed:
        status = "REMEDIATION_FAILED"
    elif tests_failed or regression_errors:
        status = "REJECTED_REGRESSION_FAILURE"
    elif not tests_executed or rag_problems:
        status = NOT_VERIFIED_STATUS
    elif quality_gate_passed:
        status = "VERIFIED_SUCCESS"
    else:
        status = "REJECTED_REGRESSION_FAILURE"

    ran = f"{tests_executed} regression tests ran on the code as it is." if tests_executed else "No tests ran."
    if regression_busy:
        ran = f"{ran} {REGRESSION_BUSY_MESSAGE}"
    resolution_details = f"Template patch check: {resolution_details} The patch was not applied. {ran}"

    defect_resolved = status == "VERIFIED_SUCCESS"
    diagnosis = _diagnosis(patch.defect_id, patch_text_passed, defect_resolved)
    severity = "HIGH" if "DEF-001" in patch.defect_id or "DEF-002" in patch.defect_id else "MEDIUM"

    return RemediationExecutionResult(
        defect_id=patch.defect_id,
        defect_name=patch.defect_name,
        diagnosis=diagnosis,
        severity=severity,
        patch=patch,
        defect_resolved=defect_resolved,
        regression_passed=regression_passed,
        regression_plan=plan,
        quality_gate_passed=quality_gate_passed,
        status=status,
        execution_time_ms=elapsed_ms,
        resolution_details=resolution_details,
        tests_executed=tests_executed,
        tests_passed=tests_passed,
        tests_failed=tests_failed,
        violations=violations,
        quality_gate_result=qg_res,
        patch_text_passed=patch_text_passed,
    )
