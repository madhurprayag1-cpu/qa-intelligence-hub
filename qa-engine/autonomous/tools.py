"""Central tool registry of the scripted pipeline runner.

Follows docs/ENGINEERING_PRINCIPLES.md:
- Central registry enforcing role-based permissions
- Structured execution telemetry for every tool invocation
- Integration with pytest, Playwright, payload pattern check, RAG benchmark, Git, DB, and Quality Gate
"""

import json
import logging
import os
import re
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

_REPO_ROOT = Path(__file__).resolve().parent.parent.parent
for _d in ["", "backend", "ai-engine", "qa-engine"]:
    _p = str(_REPO_ROOT / _d) if _d else str(_REPO_ROOT)
    if _p not in sys.path:
        sys.path.insert(0, _p)

from autonomous.contracts import AgentPermission, ToolDefinition
from autonomous.rag_report import RAG_REPORT_PATH, RagMeasurement, evaluate_gate_with_rag, read_rag_measurement
from evidence_engine import get_current_git_sha
from governance_controls import authorize_action, validate_execution_policy
from process_control import run_with_process_tree_timeout

logger = logging.getLogger(__name__)

# Home-directory prefixes (C:\Users\<name>, /home/<name>, /Users/<name>).
# Tool output is persisted under .qa/ in a public repository, so it must not
# carry the local user name of whoever ran the suite.
_HOME_PREFIX = re.compile(r"""(?i:\b[a-z]:[\\/]+users[\\/]+[^\\/"'\r\n]+)|(?<![\w.:/])/(?:home|Users)/[^/\s"']+""")


_SENSITIVE_NAME = re.compile(
    r"(?i)^(\.env(\..*)?|\.netrc|\.npmrc|\.pypirc|id_(rsa|dsa|ecdsa|ed25519)(\.pub)?|credentials(\..*)?"
    r"|secrets?(\..*)?|.*\.(pem|key|p12|pfx|jks|keystore))$"
)
# .env.example style templates hold no secrets and stay readable.
_SENSITIVE_ALLOWED = {".env.example", ".env.sample", ".env.template"}
# Paths an agent may read but never write: version control, CI, policy and committed QA evidence.
_WRITE_PROTECTED = (".git", ".github", ".qa", ".claude", ".agents", "AGENTS.md", "CLAUDE.md", "QUALITY_GATE.md")


def _path_inside_repo(relative: str, *, write: bool = False) -> Path:
    """Resolve a tool's path argument (links included) and refuse unsafe targets.

    Refused: a path outside the repository (including through a symlink), anything
    under `.git`, sensitive files (env files, keys, credentials) and, for writes,
    CI, policy and evidence locations. The check runs on the resolved path, so a
    link inside the repository cannot reach a blocked target.
    """
    root = _REPO_ROOT.resolve()
    path = (root / relative).resolve()
    if not path.is_relative_to(root):
        raise ValueError("Path is outside the repository")
    parts = path.relative_to(root).parts
    if ".git" in parts:
        raise ValueError("Path is not allowed: version control data")
    if parts and _SENSITIVE_NAME.match(parts[-1]) and parts[-1].lower() not in _SENSITIVE_ALLOWED:
        raise ValueError("Path is not allowed: sensitive file")
    if write and parts and parts[0] in _WRITE_PROTECTED:
        raise ValueError("Path is not allowed: protected location")
    return path


def _candidate_revision() -> str:
    """The revision under test, resolved the same way as in ReleaseAgent."""
    return os.getenv("VERCEL_GIT_COMMIT_SHA") or os.getenv("GITHUB_SHA") or get_current_git_sha()


def current_rag_measurement() -> RagMeasurement:
    """The benchmark report as the quality gate sees it now."""
    return read_rag_measurement(_REPO_ROOT, _candidate_revision())


def _slash_forms(path: str) -> set[str]:
    return {path, path.replace("\\", "/"), path.replace("/", "\\")}


def _runtime_home_dirs() -> list[str]:
    """Home directories of the current runtime, including nonstandard layouts
    such as D:\\Profiles\\<name> or /var/home/<name>, longest first."""
    candidates = {os.path.expanduser("~"), os.environ.get("HOME", ""), os.environ.get("USERPROFILE", "")}
    forms: set[str] = set()
    for home in candidates:
        home = home.rstrip("\\/")
        # A bare drive, "/" or a one-level home like /root would match far too
        # much and carries no personal name; the regex covers standard layouts.
        if len([part for part in home.replace("\\", "/").split("/") if part]) < 2:
            continue
        forms |= _slash_forms(home)
    return sorted(forms, key=len, reverse=True)


def _redact_local_paths(text: str) -> str:
    """Replace the repository root and any home-directory prefix in tool output."""
    for form in _slash_forms(str(_REPO_ROOT)):
        text = re.sub(re.escape(form) + r"(?![^\\/\s\"':])", "<repo>", text)
    for home in _runtime_home_dirs():
        text = re.sub(re.escape(home) + r"(?![^\\/\s\"':])", "~", text, flags=re.IGNORECASE if ":" in home else 0)
    return _HOME_PREFIX.sub("~", text)


def _resolve_python() -> str:
    py_candidates = [
        _REPO_ROOT / "backend" / ".venv" / "Scripts" / "python.exe",
        _REPO_ROOT / "backend" / ".venv" / "bin" / "python",
        _REPO_ROOT / ".venv" / "Scripts" / "python.exe",
        _REPO_ROOT / ".venv" / "bin" / "python",
    ]
    for c in py_candidates:
        if c.exists():
            return str(c)
    return sys.executable


class ToolRegistry:
    """Manages available tools, enforces agent permissions, and logs telemetry."""

    def __init__(self):
        self._tools: Dict[str, ToolDefinition] = {}
        self._handlers: Dict[str, Callable[..., Any]] = {}
        self._telemetry: List[Dict[str, Any]] = []
        self._register_default_tools()

    def register_tool(
        self,
        definition: ToolDefinition,
        handler: Callable[..., Any],
    ) -> None:
        self._tools[definition.name] = definition
        self._handlers[definition.name] = handler

    def list_tools(self) -> List[ToolDefinition]:
        return list(self._tools.values())

    def _runtime_policy(self) -> Tuple[Dict[str, Any], Any]:
        """Load bounded execution policy from environment; invalid settings fail closed."""
        try:
            policy = {
                "retries": int(os.getenv("QA_MAX_RETRIES", "0")),
                "timeout_seconds": int(os.getenv("QA_TOOL_TIMEOUT_SECONDS", "60")),
                "workers": int(os.getenv("QA_MAX_WORKERS", "1")),
                "allow_production_mutations": os.getenv("QA_ALLOW_PRODUCTION_MUTATIONS", "false").strip().lower()
                in {"1", "true", "yes"},
            }
        except (TypeError, ValueError):
            policy = {"retries": "invalid", "timeout_seconds": 0, "workers": 0, "allow_production_mutations": True}
        return policy, validate_execution_policy(policy)

    @staticmethod
    def _runtime_environment() -> str:
        signals = tuple(
            (os.getenv(name) or "").strip().lower() for name in ("QA_ENVIRONMENT", "VERCEL_ENV", "ENVIRONMENT")
        )
        # A test override must never downgrade a known production runtime.
        if any(value in {"production", "prod"} for value in signals):
            return "production"
        selected = next((value for value in signals if value), "test")
        return {"preview": "staging", "development": "local"}.get(selected, selected)

    def _runtime_timeout_seconds(self) -> int:
        policy, result = self._runtime_policy()
        if not result.passed:
            raise ValueError("Invalid execution policy: " + "; ".join(result.errors))
        return policy["timeout_seconds"]

    @staticmethod
    def _runtime_action(tool_name: str, kwargs: Dict[str, Any]) -> str:
        if tool_name == "api_client":
            method = str(kwargs.get("method", "GET")).upper()
            return "read" if method in {"GET", "HEAD", "OPTIONS"} else "write"
        if tool_name == "evidence_store":
            return "read"
        if tool_name in {"file_editor", "catalog_tool"}:
            return "write"
        if tool_name in {
            "pytest_runner",
            "playwright_runner",
            "security_scanner",
            "performance_runner",
            "rag_evaluator",
            "database_inspector",
        }:
            return "run_test"
        if tool_name == "quality_gate_evaluator":
            return "report"
        return "analyze"

    def invoke(
        self,
        tool_name: str,
        caller_permission: AgentPermission,
        caller_agent_id: str,
        **kwargs: Any,
    ) -> Dict[str, Any]:
        """Invoke only after role permissions and runtime governance both pass."""
        start = time.perf_counter()
        call_id = f"CALL-{int(time.time() * 1000)}"

        if tool_name not in self._tools:
            return {
                "call_id": call_id,
                "tool_name": tool_name,
                "status": "ERROR",
                "error": f"Tool '{tool_name}' not registered in ToolRegistry",
                "duration_ms": 0.0,
            }

        definition = self._tools[tool_name]

        # Permission hierarchy validation
        if not self._is_permission_allowed(caller_permission, definition.required_permission):
            return {
                "call_id": call_id,
                "tool_name": tool_name,
                "status": "PERMISSION_DENIED",
                "error": (
                    f"Agent '{caller_agent_id}' with permission {caller_permission.value} "
                    f"cannot invoke '{tool_name}' requiring {definition.required_permission.value}"
                ),
                "duration_ms": 0.0,
            }

        policy, policy_result = self._runtime_policy()
        if not policy_result.passed:
            return {
                "call_id": call_id,
                "tool_name": tool_name,
                "status": "PERMISSION_DENIED",
                "error": "Invalid execution policy: " + "; ".join(policy_result.errors),
                "duration_ms": 0.0,
            }

        environment = self._runtime_environment()
        # Test runners can execute arbitrary database-mutating tests. Never run
        # them in production, even when their registry action is "run_test".
        # Deny the whole runner family to avoid inherited production credentials.
        if environment in {"production", "prod"} and tool_name in {
            "pytest_runner",
            "playwright_runner",
            "security_scanner",
            "performance_runner",
            "rag_evaluator",
            "database_inspector",
        }:
            return {
                "call_id": call_id,
                "tool_name": tool_name,
                "status": "PERMISSION_DENIED",
                "error": "Test and inspection runners are prohibited in production",
                "duration_ms": 0.0,
            }

        authorization = authorize_action(self._runtime_action(tool_name, kwargs), environment)
        if not authorization.passed:
            return {
                "call_id": call_id,
                "tool_name": tool_name,
                "status": "PERMISSION_DENIED",
                "error": "; ".join(authorization.errors),
                "duration_ms": 0.0,
            }

        handler = self._handlers[tool_name]
        status = "SUCCESS"
        result: Any = None
        error_msg: Optional[str] = None

        try:
            result = handler(**kwargs)
        except Exception as exc:
            logger.debug("Tool %r failed", tool_name, exc_info=True)
            status = "FAILED"
            error_msg = str(exc)

        elapsed_ms = (time.perf_counter() - start) * 1000.0

        telemetry_record = {
            "call_id": call_id,
            "tool_name": tool_name,
            "caller_agent_id": caller_agent_id,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "duration_ms": round(elapsed_ms, 2),
            "status": status,
            "error": error_msg,
        }
        self._telemetry.append(telemetry_record)

        return {
            "call_id": call_id,
            "tool_name": tool_name,
            "status": status,
            "result": result,
            "error": error_msg,
            "duration_ms": round(elapsed_ms, 2),
        }

    def _is_permission_allowed(self, caller: AgentPermission, required: AgentPermission) -> bool:
        # Hierarchy definition
        hierarchy = {
            AgentPermission.PRODUCTION_READ_ONLY: 1,
            AgentPermission.READ_ONLY: 2,
            AgentPermission.READ_ANALYZE: 3,
            AgentPermission.READ_EXECUTE: 4,
            AgentPermission.READ_WRITE_BRANCH: 5,
            AgentPermission.RELEASE: 6,
        }
        return hierarchy.get(caller, 0) >= hierarchy.get(required, 0)

    # --------------------------------------------------------------------------
    # Default Core Tools Registration
    # --------------------------------------------------------------------------
    def _register_default_tools(self) -> None:
        # 1. repo_reader
        self.register_tool(
            ToolDefinition(
                name="repo_reader",
                description="Read repository source files safely without side-effects",
                required_permission=AgentPermission.READ_ONLY,
            ),
            self._tool_repo_reader,
        )

        # 2. repo_search
        self.register_tool(
            ToolDefinition(
                name="repo_search",
                description="Search repository files by keyword or pattern",
                required_permission=AgentPermission.READ_ONLY,
            ),
            self._tool_repo_search,
        )

        # 3. git_status
        self.register_tool(
            ToolDefinition(
                name="git_status",
                description="Inspect working tree status, branch, and current commit SHA",
                required_permission=AgentPermission.READ_ONLY,
            ),
            self._tool_git_status,
        )

        # 4. catalog_tool
        self.register_tool(
            ToolDefinition(
                name="catalog_tool",
                description="Query and verify the Master Capability Inventory",
                required_permission=AgentPermission.READ_ONLY,
            ),
            self._tool_catalog,
        )

        # 5. pytest_runner
        self.register_tool(
            ToolDefinition(
                name="pytest_runner",
                description="Execute Pytest suites with JUnit XML generation and selective targets",
                required_permission=AgentPermission.READ_EXECUTE,
            ),
            self._tool_pytest_runner,
        )

        # 6. playwright_runner
        self.register_tool(
            ToolDefinition(
                name="playwright_runner",
                description="Execute Playwright E2E suites with JSON reporter telemetry",
                required_permission=AgentPermission.READ_EXECUTE,
            ),
            self._tool_playwright_runner,
        )

        # 7. security_scanner
        self.register_tool(
            ToolDefinition(
                name="security_scanner",
                description="Check payload text for OWASP, SQLi, and unmasked card number patterns (no HTTP requests)",
                required_permission=AgentPermission.READ_EXECUTE,
            ),
            self._tool_security_scanner,
        )

        # 8. performance_runner
        self.register_tool(
            ToolDefinition(
                name="performance_runner",
                description="Run high-concurrency performance benchmark asserting SLA latency thresholds",
                required_permission=AgentPermission.READ_EXECUTE,
            ),
            self._tool_performance_runner,
        )

        # 9. rag_evaluator
        self.register_tool(
            ToolDefinition(
                name="rag_evaluator",
                description="Run the RAG tests and the benchmark, and return the measured scores",
                required_permission=AgentPermission.READ_EXECUTE,
            ),
            self._tool_rag_evaluator,
        )

        # 10. database_inspector
        self.register_tool(
            ToolDefinition(
                name="database_inspector",
                description="Verify database schemas, relations, transactions, and persistence invariants",
                required_permission=AgentPermission.READ_EXECUTE,
            ),
            self._tool_database_inspector,
        )

        # 11. api_client
        self.register_tool(
            ToolDefinition(
                name="api_client",
                description="Issue REST API calls against the local FastAPI test client",
                required_permission=AgentPermission.READ_EXECUTE,
            ),
            self._tool_api_client,
        )

        # 12. quality_gate_evaluator
        self.register_tool(
            ToolDefinition(
                name="quality_gate_evaluator",
                description="Evaluate multi-signal Quality Gate policy against execution inputs",
                required_permission=AgentPermission.READ_EXECUTE,
            ),
            self._tool_quality_gate_evaluator,
        )

        # 13. evidence_store
        self.register_tool(
            ToolDefinition(
                name="evidence_store",
                description="Read retained execution evidence and telemetry summaries",
                required_permission=AgentPermission.READ_EXECUTE,
            ),
            self._tool_evidence_store,
        )

        # 14. file_editor
        self.register_tool(
            ToolDefinition(
                name="file_editor",
                description="Safely apply controlled code fixes and file edits within workspace",
                required_permission=AgentPermission.READ_WRITE_BRANCH,
            ),
            self._tool_file_editor,
        )

    # --------------------------------------------------------------------------
    # Tool Implementations
    # --------------------------------------------------------------------------
    def _tool_repo_reader(self, file_path: str) -> Dict[str, Any]:
        p = _path_inside_repo(file_path)
        if not p.exists():
            raise FileNotFoundError(f"File not found: {file_path}")
        return {
            "file_path": file_path,
            "size_bytes": p.stat().st_size,
            "content": p.read_text(encoding="utf-8", errors="replace"),
        }

    def _tool_repo_search(self, query: str, directory: str = "") -> List[str]:
        target_dir = _path_inside_repo(directory)
        matches = []
        for root, _, files in os.walk(target_dir):
            if any(skip in root for skip in [".venv", "node_modules", ".git", "__pycache__", "dist"]):
                continue
            for f in files:
                full = Path(root) / f
                try:
                    _path_inside_repo(str(full.relative_to(_REPO_ROOT)))  # skip secrets and links out
                    if query in full.read_text(encoding="utf-8", errors="ignore"):
                        matches.append(str(full.relative_to(_REPO_ROOT)).replace("\\", "/"))
                except (OSError, ValueError):  # unreadable file, or a path outside the repo
                    pass
        return matches

    def _tool_git_status(self) -> Dict[str, Any]:
        sha_out = subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=str(_REPO_ROOT), text=True, timeout=self._runtime_timeout_seconds()
        ).strip()
        branch_out = subprocess.check_output(
            ["git", "branch", "--show-current"], cwd=str(_REPO_ROOT), text=True, timeout=self._runtime_timeout_seconds()
        ).strip()
        porcelain_out = subprocess.check_output(
            ["git", "status", "--porcelain"], cwd=str(_REPO_ROOT), text=True, timeout=self._runtime_timeout_seconds()
        ).strip()
        return {
            "commit_sha": sha_out,
            "branch": branch_out,
            "is_clean": len(porcelain_out) == 0,
            "changed_files": [line.strip() for line in porcelain_out.splitlines() if line.strip()],
        }

    def _tool_catalog(self, domain: Optional[str] = None) -> Dict[str, Any]:
        from catalog_manager import generate_and_save_catalogs

        cat_file = _REPO_ROOT / "tests" / "catalog" / "master_catalog.json"
        if not cat_file.exists():
            generate_and_save_catalogs()
        with open(cat_file, "r", encoding="utf-8") as f:
            data = json.load(f)
        if domain and domain.lower() != "all":
            caps = [c for c in data.get("capabilities", []) if c.get("domain", "").lower() == domain.lower()]
            return {"total": len(caps), "domain": domain, "capabilities": caps}
        return data

    def _tool_pytest_runner(
        self,
        targets: Optional[List[str]] = None,
        junit_xml: Optional[str] = None,
        markers: Optional[str] = None,
    ) -> Dict[str, Any]:
        xml_path = _path_inside_repo(junit_xml or "test-results/autonomous-pytest.xml")
        xml_path.parent.mkdir(parents=True, exist_ok=True)
        py_exe = _resolve_python()

        cmd = [py_exe, "-m", "pytest", f"--junitxml={xml_path}", "-q"]
        if markers:
            cmd.extend(["-m", markers])
        if targets:
            cmd.extend(targets)

        p = subprocess.run(
            cmd,
            cwd=str(_REPO_ROOT),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=self._runtime_timeout_seconds(),
        )
        from evidence_engine import EvidenceEngine

        engine = EvidenceEngine()
        records = engine.parse_junit_xml(xml_path)

        return {
            "exit_code": p.returncode,
            "passed": p.returncode == 0,
            "total_tests": len(records),
            "passed_tests": sum(1 for r in records if r.status == "PASS"),
            "failed_tests": sum(1 for r in records if r.status == "FAIL"),
            "junit_xml": str(xml_path.relative_to(_REPO_ROOT)).replace("\\", "/"),
            "output_tail": _redact_local_paths(p.stdout + "\n" + p.stderr)[-500:],
        }

    def _tool_playwright_runner(
        self,
        specs: Optional[List[str]] = None,
        json_report: Optional[str] = None,
    ) -> Dict[str, Any]:
        default_rep_path = _REPO_ROOT / "test-results" / "playwright-report.json"
        rep_path = (_REPO_ROOT / json_report if json_report else default_rep_path).resolve()
        if not rep_path.is_relative_to(_REPO_ROOT / "test-results") or rep_path.suffix != ".json":
            raise ValueError("Playwright reports must be JSON files under test-results")
        rep_path.parent.mkdir(parents=True, exist_ok=True)

        cmd = ["node", str(_REPO_ROOT / "node_modules" / "playwright" / "cli.js"), "test"]
        if specs:
            cmd.extend(["--", *specs])

        env = os.environ.copy()
        env.pop("BASE_URL", None)
        env["PLAYWRIGHT_JSON_OUTPUT_FILE"] = str(rep_path)
        rep_path.unlink(missing_ok=True)
        try:
            p = run_with_process_tree_timeout(
                cmd,
                cwd=str(_REPO_ROOT),
                env=env,
                timeout=self._runtime_timeout_seconds(),
            )
        except subprocess.TimeoutExpired:
            rep_path.unlink(missing_ok=True)
            raise

        from evidence_engine import EvidenceEngine

        engine = EvidenceEngine()
        records = engine.parse_playwright_json(rep_path)

        return {
            "exit_code": p.returncode,
            "passed": p.returncode == 0,
            "total_tests": len(records),
            "passed_tests": sum(1 for r in records if r.status == "PASS"),
            "failed_tests": sum(1 for r in records if r.status == "FAIL"),
            "report_path": str(rep_path.relative_to(_REPO_ROOT)).replace("\\", "/"),
            "output_tail": _redact_local_paths(p.stdout + "\n" + p.stderr)[-500:],
        }

    def _tool_security_scanner(self, mode: str = "gate") -> Dict[str, Any]:
        from security_scanner import read_scan_report

        py_exe = _resolve_python()
        out_json = _REPO_ROOT / "test-results" / "autonomous-security.json"
        out_json.parent.mkdir(parents=True, exist_ok=True)
        # Never reuse the report of an earlier run.
        out_json.unlink(missing_ok=True)
        cmd = [
            py_exe,
            str(_REPO_ROOT / "qa-engine" / "security_scanner.py"),
            "--mode",
            mode,
            "--output-json",
            str(out_json),
        ]
        p = subprocess.run(
            cmd,
            cwd=str(_REPO_ROOT),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=self._runtime_timeout_seconds(),
        )
        report = read_scan_report(out_json, p.returncode)
        if report is None:
            logger.warning("No readable payload pattern report at %s", out_json)
            report = {"status": "NOT_EVALUATED"}
        return {
            "exit_code": p.returncode,
            "status": report["status"],
            "vulnerabilities": report.get("vulnerabilities_count"),
            "compliance_rate": report.get("compliance_rate"),
            "findings": report.get("findings", []),
        }

    def _tool_performance_runner(self) -> Dict[str, Any]:
        import asyncio
        from fastapi.testclient import TestClient
        from app.main import app
        from load_generator import execute_load_test

        client = TestClient(app)

        async def _call():
            client.get("/health")

        res = asyncio.run(execute_load_test(_call, total_requests=25, concurrency=5))
        return {
            "endpoint": "/health",
            "total_requests": res.total_requests,
            "successful_requests": res.successful_requests,
            "p95_latency_ms": res.p95_latency_ms,
            "sla_threshold_ms": 250.0,
            "within_sla": res.p95_latency_ms < 250.0,
        }

    def _tool_rag_evaluator(self) -> Dict[str, Any]:
        py_exe = _resolve_python()
        report_path = _REPO_ROOT / RAG_REPORT_PATH
        # Never reuse the report of an earlier run.
        report_path.unlink(missing_ok=True)
        revision = _candidate_revision()
        benchmark = subprocess.run(
            [py_exe, str(_REPO_ROOT / "ai-engine" / "run_rag_benchmark.py"), "--output-json", str(report_path)],
            cwd=str(_REPO_ROOT),
            env={**os.environ, "GITHUB_SHA": revision},
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=self._runtime_timeout_seconds(),
        )
        rag = read_rag_measurement(_REPO_ROOT, revision)
        cmd = [
            py_exe,
            "-m",
            "pytest",
            "tests/ai/test_rag_comprehensive_audit.py",
            "-q",
        ]
        p = subprocess.run(
            cmd,
            cwd=str(_REPO_ROOT),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=self._runtime_timeout_seconds(),
        )
        metrics = rag.report.get("metrics", {})
        cases = rag.report.get("cases", [])
        return {
            "exit_code": p.returncode,
            "benchmark_exit_code": benchmark.returncode,
            "passed": p.returncode == 0 and benchmark.returncode == 0 and rag.usable,
            "status": "MEASURED" if rag.scores else "NOT_MEASURED",
            "problems": list(rag.problems),
            "evaluated_cases": rag.report.get("total_queries", 0),
            "groundedness_score": metrics.get("groundedness"),
            "truthful_refusal_score": metrics.get("truthful_refusal"),
            "hallucination_rate": metrics.get("hallucination_rate"),
            "dimensions_covered": sorted({case["dimension"] for case in cases if case.get("dimension")}),
        }

    def _tool_database_inspector(self) -> Dict[str, Any]:
        py_exe = _resolve_python()
        cmd = [
            py_exe,
            "-m",
            "pytest",
            "tests/database/test_database_invariants.py",
            "-q",
        ]
        p = subprocess.run(
            cmd, cwd=str(_REPO_ROOT), capture_output=True, text=True, timeout=self._runtime_timeout_seconds()
        )
        return {
            "exit_code": p.returncode,
            "passed": p.returncode == 0,
            "invariants_verified": [
                "foreign_keys",
                "transaction_rollback",
                "unique_booking_ref",
                "atomic_inventory_locks",
                "rag_chunk_metadata_persistence",
            ],
        }

    def _tool_api_client(self, method: str, path: str, json_data: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        from fastapi.testclient import TestClient
        from app.main import app

        client = TestClient(app)
        m = method.upper()
        if m == "GET":
            res = client.get(path)
        elif m == "POST":
            res = client.post(path, json=json_data)
        elif m == "PUT":
            res = client.put(path, json=json_data)
        elif m == "DELETE":
            res = client.delete(path)
        else:
            raise ValueError(f"Unsupported HTTP method: {method}")

        return {
            "status_code": res.status_code,
            "data": res.json() if "application/json" in res.headers.get("content-type", "") else res.text,
        }

    def _tool_quality_gate_evaluator(
        self,
        total_tests: int,
        passed_tests: int,
        failed_tests: int,
        critical_defects: int = 0,
        security_findings: int = 0,
        policy_name: str = "PRODUCTION_STRICT",
    ) -> Dict[str, Any]:
        from quality_gate import PRESET_POLICIES, QualityGateInput

        gate_input = QualityGateInput(
            total_tests=total_tests,
            passed_tests=passed_tests,
            failed_tests=failed_tests,
            critical_defects=critical_defects,
            contract_failures=0,
            security_vulnerabilities=security_findings,
        )
        pol = PRESET_POLICIES.get(policy_name, PRESET_POLICIES["PRODUCTION_STRICT"])
        rag = current_rag_measurement()
        result = evaluate_gate_with_rag(gate_input, pol, rag)
        return {
            "passed": result.passed,
            "status": result.status,
            "policy": policy_name,
            "violations": result.violations,
            "rag_evaluation": rag.summary(),
            "evaluated_at": result.evaluated_at,
        }

    def _tool_evidence_store(self, run_id: Optional[str] = None) -> Dict[str, Any]:
        from evidence_engine import EvidenceEngine

        engine = EvidenceEngine()
        latest = engine.get_latest_evidence()
        if not latest:
            return {"status": "NO_EVIDENCE"}
        return {
            "run_id": latest.run_id,
            "total_tests": latest.total_tests,
            "passed_tests": latest.passed_tests,
            "failed_tests": latest.failed_tests,
            "skipped_tests": latest.skipped_tests,
            "execution_complete": latest.execution_complete,
            "pass_rate": latest.pass_rate,
            "timestamp": latest.timestamp,
            "commit_sha": latest.commit_sha,
        }

    def _tool_file_editor(self, file_path: str, content: str) -> Dict[str, Any]:
        target = _path_inside_repo(file_path, write=True)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        return {
            "file_path": file_path,
            "bytes_written": len(content.encode("utf-8")),
            "status": "WRITTEN",
        }


# Global tool registry singleton
tool_registry = ToolRegistry()
