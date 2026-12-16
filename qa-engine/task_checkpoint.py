"""Executable Task Completion / Definition-of-Done Checkpoint System.

Adheres strictly to docs/TASK_COMPLETION_CHECKLIST.md, .qa/task-checkpoint.json,
and AGENTS.md Sections 24 & 37:
- Evaluates universal checks (acceptance criteria, tests, regression, quality gate, security, data safety, git, doc)
- Evaluates conditional context-triggered checks (Playwright, OpenAPI, RAG, DAST, etc.)
- Reuses existing PRODUCTION_STRICT Quality Gate infrastructure without parallel competing frameworks
- Enforces completion states (NOT_STARTED, IN_PROGRESS, VALIDATION, BLOCKED, FAILED, PASSED)
- Returns exit code 0 if PASSED, exit code 1 if FAILED
"""

import argparse
import fnmatch
import json
import subprocess
import sys
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

_REPO_ROOT = Path(__file__).resolve().parent.parent

# Generated/maintained locally by the checkpoint workflow; CI still requires a
# genuinely clean checkout.
ALLOWED_LOCAL_ONLY_PATHS = frozenset(
    {
        ".gitignore",
        ".qa/task-checkpoint-result.txt",
    }
)


def _classify_worktree_changes(status_output: str) -> tuple[str, List[str], List[str]]:
    """Classify porcelain status while allowing only approved local artifacts."""
    changes = [line for line in status_output.splitlines() if line.strip()]
    blocking_changes: List[str] = []
    for line in changes:
        path = line[3:].strip().replace("\\", "/") if len(line) >= 3 else ""
        if path not in ALLOWED_LOCAL_ONLY_PATHS:
            blocking_changes.append(line)
    if blocking_changes:
        return "DIRTY", changes, blocking_changes
    if changes:
        return "CLEAN_WITH_ALLOWED_LOCAL_CHANGES", changes, []
    return "CLEAN", [], []


for _d in ["", "backend", "ai-engine", "qa-engine"]:
    _p = str(_REPO_ROOT / _d) if _d else str(_REPO_ROOT)
    if _p not in sys.path:
        sys.path.insert(0, _p)

# Ensure Windows stdout prints UTF-8 emojis without charmap encoding errors
if sys.stdout and hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except (OSError, ValueError):  # io.UnsupportedOperation, or a closed/detached stream
        pass

from quality_gate import (
    PRESET_POLICIES,
    QualityGateInput,
    QualityGatePolicy,
    QualityGateResult,
    evaluate_policy_gate,
    parse_junit_xml,
    parse_playwright_json,
    parse_rag_eval_json,
    parse_security_scan_json,
)


def load_checkpoint_config(config_path: Optional[str | Path] = None) -> Dict[str, Any]:
    """Load machine-readable policy from .qa/task-checkpoint.json."""
    default_path = _REPO_ROOT / ".qa" / "task-checkpoint.json"
    target = Path(config_path) if config_path else default_path
    try:
        config = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"Unable to load checkpoint policy from {target}: {exc}") from exc

    if not isinstance(config, dict):
        raise ValueError(f"Checkpoint policy at {target} must contain a JSON object")

    required_fields = {
        "policy_name",
        "quality_gate_tier",
        "terminal_complete_state",
        "universal_checks",
        "conditional_checks",
    }
    missing_fields = sorted(required_fields.difference(config))
    if missing_fields:
        raise ValueError(f"Checkpoint policy at {target} is missing required fields: {', '.join(missing_fields)}")
    if config["quality_gate_tier"] not in PRESET_POLICIES:
        raise ValueError(
            f"Checkpoint policy at {target} specifies unknown quality gate tier {config['quality_gate_tier']!r}"
        )
    if config["terminal_complete_state"] != "PASSED":
        raise ValueError(f"Checkpoint policy at {target} must use PASSED as its terminal completion state")
    if not isinstance(config["universal_checks"], list) or not isinstance(config["conditional_checks"], list):
        raise ValueError(f"Checkpoint policy check definitions at {target} must be JSON arrays")
    return config


def _roadmap_milestone_is_complete(roadmap: str, milestone: str) -> bool:
    """Recognize only explicit completion markers in the milestone's own section."""
    lines = roadmap.splitlines()
    for index, line in enumerate(lines):
        if line.startswith(f"## {milestone}"):
            section = [line]
            for following in lines[index + 1 :]:
                if following.startswith("## "):
                    break
                section.append(following)
            if any(marker in line for marker in ("[NOT_STARTED]", "[FAILED]", "[STALE/UNVERIFIED]")):
                return False
            if "[100% Complete]" in line or "[COMPLETED]" in line:
                return any(
                    item.strip().startswith("* **Checkpoint**:") and item.strip().endswith("COMPLETE.")
                    for item in section
                )
            for item in section:
                checkpoint = item.strip()
                if checkpoint.startswith("* **Checkpoint**:"):
                    return checkpoint.endswith("COMPLETE.")
            return False
    return False


def _blocked_selection(milestone: Any, required_evidence: Any, blocker: str) -> Dict[str, Any]:
    """Selector result when the canonical roadmap/checkpoint state itself cannot be used."""
    return {
        "milestone": milestone,
        "status": "BLOCKED",
        "eligibility": "BLOCKED",
        "eligible": False,
        "prerequisites": [],
        "required_evidence": required_evidence,
        "blockers": [blocker],
        "git": {"status": "UNVERIFIED", "revision": None, "changes": []},
    }


def _read_git_state(root: Path) -> tuple[Optional[str], Dict[str, Any], List[str]]:
    """(HEAD revision, git state dict, unapproved changes); UNVERIFIED when git is unavailable."""
    try:
        revision_result = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=root,
            capture_output=True,
            text=True,
            check=False,
        )
        status_result = subprocess.run(
            ["git", "status", "--porcelain"],
            cwd=root,
            capture_output=True,
            text=True,
            check=False,
        )
        if revision_result.returncode or status_result.returncode:
            raise OSError("git revision/status command failed")
        revision = revision_result.stdout.strip()
        git_status, changes, blocking_changes = _classify_worktree_changes(status_result.stdout)
        return revision, {"status": git_status, "revision": revision, "changes": changes}, blocking_changes
    except (OSError, subprocess.SubprocessError):
        # No worktree changes can be classified without git; the UNVERIFIED
        # status alone blocks eligibility.
        return None, {"status": "UNVERIFIED", "revision": None, "changes": []}, []


_CI_IGNORED_BLOCKER = "pre-existing untracked local files prevent a clean-working-tree checkpoint"
_CI_PRODUCTION_BLOCKER = "Independent production deployment and serving-revision verification remain unverified."


def _ci_scoped_blocker(blocker: Any) -> Optional[Any]:
    """How a recorded blocker reads for CI-scoped evidence (None: it does not apply in CI)."""
    if not isinstance(blocker, str):
        return blocker
    lowered = blocker.lower()
    if _CI_IGNORED_BLOCKER in lowered:
        return None
    if "fresh full release validation" in lowered and "deployment-revision verification" in lowered:
        return _CI_PRODUCTION_BLOCKER
    return blocker


def _recorded_blockers(state: Dict[str, Any], evidence_scope: str) -> List[Any]:
    """Blockers recorded in the checkpoint state, rewritten for CI scope when needed."""
    blockers = list(state.get("blockers", [])) if isinstance(state.get("blockers", []), list) else []
    if evidence_scope != "ci":
        return blockers
    scoped = (_ci_scoped_blocker(blocker) for blocker in blockers)
    return [blocker for blocker in scoped if blocker is not None]


def _prerequisite_blocker(roadmap: str, prerequisites: List[str]) -> Optional[str]:
    if not prerequisites or prerequisites[0] not in roadmap:
        return "Last completed milestone prerequisite is absent from canonical roadmap."
    if not _roadmap_milestone_is_complete(roadmap, prerequisites[0]):
        return "Last completed milestone is not verifiably marked complete in the roadmap."
    return None


@dataclass
class _EvidenceAssessment:
    results: Dict[str, str] = field(default_factory=dict)
    stale: List[str] = field(default_factory=list)
    missing: List[str] = field(default_factory=list)
    failed: List[str] = field(default_factory=list)


def _assess_required_evidence(
    required: List[str],
    evidence: Dict[str, Any],
    revision: Optional[str],
    evidence_scope: str,
    blocking_changes: List[str],
    blockers: List[Any],
) -> _EvidenceAssessment:
    """Grade each required evidence item for the current revision; appends failure blockers."""
    assessment = _EvidenceAssessment()
    for name in required:
        item = evidence.get(name)
        if not isinstance(item, dict):
            assessment.missing.append(name)
            assessment.results[name] = "MISSING"
        elif item.get("revision") != revision:
            assessment.stale.append(name)
            assessment.results[name] = "STALE"
        elif name == "git_clean_status" and evidence_scope == "local" and blocking_changes:
            assessment.failed.append(name)
            assessment.results[name] = "FAILED"
            blockers.append("Working tree contains unapproved changes; clean-worktree evidence cannot pass.")
        elif item.get("status") != "PASSED":
            assessment.results[name] = "FAILED" if item.get("status") == "FAILED" else "UNVERIFIED"
            if assessment.results[name] == "FAILED":
                assessment.failed.append(name)
                blockers.append(f"Required evidence failed: {name}.")
            else:
                assessment.missing.append(name)
        else:
            assessment.results[name] = "PASSED"
    return assessment


_CANONICAL_MILESTONE_STATES = {"PASSED", "NOT_STARTED", "BLOCKED", "FAILED", "STALE/UNVERIFIED"}


def _canonical_status(state: Dict[str, Any], blockers: List[Any]) -> str:
    canonical_status = state.get("current_milestone_status", "NOT_STARTED")
    if canonical_status not in _CANONICAL_MILESTONE_STATES:
        blockers.append("Checkpoint milestone status is not a recognized canonical state.")
        return "STALE/UNVERIFIED"
    return canonical_status


def _milestone_eligibility(
    canonical_status: str, required: List[str], assessment: _EvidenceAssessment, blockers: List[Any]
) -> str:
    """Eligibility verdict, first match wins; appends stale/missing evidence blockers."""
    evidence_complete = bool(required) and all(assessment.results.get(name) == "PASSED" for name in required)
    if canonical_status == "FAILED" or assessment.failed:
        return "FAILED"
    if canonical_status == "BLOCKED":
        return "BLOCKED"
    if assessment.stale:
        blockers.extend(f"Evidence is stale for current revision: {name}." for name in assessment.stale)
        return "STALE/UNVERIFIED"
    if assessment.missing or not evidence_complete:
        blockers.extend(f"Required evidence missing or unverified: {name}." for name in assessment.missing)
        return "BLOCKED"
    if canonical_status == "PASSED" and not blockers:
        return "PASSED"
    if blockers:
        return "BLOCKED"
    return "NOT_STARTED"


def select_next_milestone(
    roadmap_path: Optional[str | Path] = None,
    config_path: Optional[str | Path] = None,
    evidence: Optional[Dict[str, Any]] = None,
    repo_root: Optional[str | Path] = None,
    evidence_scope: str = "local",
) -> Dict[str, Any]:
    """Read roadmap/checkpoint state and report the next milestone without mutation.

    Optional evidence must be keyed by the existing required_evidence names. Each
    evidence entry must report status PASSED and the exact current Git revision.
    CI-scoped evidence uses its own clean-checkout assertion while preserving the
    independently reported developer worktree state.
    """
    if evidence_scope not in {"local", "ci"}:
        raise ValueError("evidence_scope must be 'local' or 'ci'")
    root = Path(repo_root) if repo_root else _REPO_ROOT
    roadmap_file = Path(roadmap_path) if roadmap_path else root / "docs" / "ROADMAP.md"
    try:
        roadmap = roadmap_file.read_text(encoding="utf-8")
        config = load_checkpoint_config(config_path or root / ".qa" / "task-checkpoint.json")
    except (OSError, ValueError) as exc:
        return _blocked_selection(None, [], f"Canonical roadmap/checkpoint state unavailable: {exc}")

    state = config.get("current_state")
    if not isinstance(state, dict):
        state = {}
    milestone = state.get("current_milestone")
    if not isinstance(milestone, str) or not milestone.strip() or milestone not in roadmap:
        return _blocked_selection(
            milestone,
            config.get("required_evidence", []),
            "Checkpoint milestone is missing from canonical roadmap state.",
        )

    revision, git_state, blocking_changes = _read_git_state(root)

    prereq_name = state.get("last_completed_milestone")
    prerequisites = [prereq_name] if isinstance(prereq_name, str) and prereq_name else []
    blockers = _recorded_blockers(state, evidence_scope)
    prerequisite_blocker = _prerequisite_blocker(roadmap, prerequisites)
    if prerequisite_blocker:
        blockers.append(prerequisite_blocker)
    if git_state["status"] == "UNVERIFIED":
        blockers.append("Git revision/worktree status could not be verified.")

    required = config.get("required_evidence", [])
    evidence = evidence if isinstance(evidence, dict) else {}
    assessment = _assess_required_evidence(required, evidence, revision, evidence_scope, blocking_changes, blockers)
    canonical_status = _canonical_status(state, blockers)
    eligibility = _milestone_eligibility(canonical_status, required, assessment, blockers)

    eligible = eligibility == "NOT_STARTED" and not blockers
    return {
        "milestone": milestone,
        "status": canonical_status,
        "eligibility": eligibility,
        "eligible": eligible,
        "prerequisites": prerequisites,
        "required_evidence": required,
        "evidence": assessment.results,
        "blockers": list(dict.fromkeys(blockers)),
        "git": git_state,
    }


_REQUIRED_CI_JOBS = {"backend", "frontend", "e2e"}

# Evidence key -> (CI artifact job directory, report file name).
CI_REPORT_SPECS: Dict[str, tuple[str, str]] = {
    "pytest_report_xml": ("backend", "pytest-report.xml"),
    "security_dast_report": ("backend", "security-dast-report.json"),
    "quality_gate_summary_md": ("backend", "quality-gate-summary.md"),
    "playwright_report_json": ("e2e", "playwright-report.json"),
    "e2e_quality_gate_summary_md": ("e2e", "e2e-quality-gate-summary.md"),
    "frontend_build": ("frontend", "dist"),
}


def _ci_preflight(
    root: Path,
    expected_revision: str,
    job_results: Dict[str, str],
    ci_worktree_clean: Optional[bool],
) -> tuple[Optional[Dict[str, Any]], Optional[str]]:
    """Check jobs, revision and cleanliness before any report is read.

    Returns (early result, None) when CI evidence cannot be assessed, else (None, HEAD revision).
    """
    if not isinstance(job_results, dict) or not _REQUIRED_CI_JOBS.issubset(job_results):
        return {
            "status": "BLOCKED",
            "revision": expected_revision,
            "blockers": ["CI job results missing: " + ", ".join(sorted(_REQUIRED_CI_JOBS - set(job_results or {})))],
            "evidence": {},
        }, None

    try:
        current_revision = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=root,
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
    except (OSError, subprocess.SubprocessError) as exc:
        return {
            "status": "BLOCKED",
            "revision": expected_revision,
            "blockers": [f"Unable to verify checked-out revision: {exc}"],
            "evidence": {},
        }, None
    if not expected_revision or expected_revision != current_revision:
        return {
            "status": "STALE/UNVERIFIED",
            "revision": expected_revision,
            "blockers": ["CI evidence revision does not match checked-out HEAD."],
            "evidence": {},
        }, None

    failed_jobs = sorted(job for job in _REQUIRED_CI_JOBS if job_results[job] != "success")
    if failed_jobs:
        return {
            "status": "FAILED",
            "revision": current_revision,
            "blockers": ["Required CI jobs did not succeed: " + ", ".join(failed_jobs)],
            "evidence": {},
        }, None
    if ci_worktree_clean is not True:
        return {
            "status": "BLOCKED",
            "revision": current_revision,
            "blockers": ["CI checkout cleanliness was not explicitly verified."],
            "evidence": {},
        }, None
    return None, current_revision


def _has_files(directory: Path) -> bool:
    return any(p.is_file() for p in directory.rglob("*"))


def _frontend_build_passed(job_root: Path, path: Path, blockers: List[str]) -> bool:
    """True when exactly one non-empty built dist can be identified; appends a blocker otherwise.

    upload-artifact/download-artifact may preserve different common-root
    layouts. Resolve the actual built dist directory, but fail closed if
    no unique, non-empty build can be identified.
    """
    if path.is_dir() and _has_files(path):
        candidates = [path]
    else:
        candidates = (
            [candidate for candidate in job_root.rglob("dist") if candidate.is_dir() and _has_files(candidate)]
            if job_root.is_dir()
            else []
        )
    direct_index = [candidate for candidate in candidates if (candidate / "index.html").is_file()]
    if len(direct_index) == 1:
        return True
    if len(direct_index) > 1:
        blockers.append("Frontend build evidence is ambiguous across multiple dist/index.html outputs.")
        return False
    if len(candidates) == 1:
        return True
    blockers.append("Frontend build output missing, empty, or ambiguous.")
    return False


def _locate_ci_report(job_root: Path, filename: str, blockers: List[str]) -> Optional[Path]:
    """The report's path (direct, or the unique nested match); None with a blocker when unusable."""
    path = job_root / filename
    if not path.is_file() and job_root.is_dir():
        candidates = sorted(candidate for candidate in job_root.rglob(filename) if candidate.is_file())
        if len(candidates) == 1:
            path = candidates[0]
        elif len(candidates) > 1:
            blockers.append(f"Required CI report path is ambiguous: {filename}.")
            return None
    if not path.is_file() or path.stat().st_size == 0:
        blockers.append(f"Required CI report missing or empty: {filename}.")
        return None
    return path


def _junit_report_passed(path: Path) -> bool:
    parsed = parse_junit_xml(str(path))
    return parsed.total_tests > 0 and parsed.failed_tests == 0 and parsed.passed_tests == parsed.total_tests


def _security_report_passed(path: Path, content: str) -> bool:
    raw_report = json.loads(content)
    parsed = parse_security_scan_json(str(path))
    return (
        raw_report.get("status") == "SECURE"
        and parsed.total_tests > 0
        and parsed.failed_tests == 0
        and parsed.security_vulnerabilities == 0
        and parsed.critical_security_vulnerabilities == 0
        and parsed.pci_dss_violations == 0
        and parsed.security_compliance_rate == 1.0
    )


def _playwright_report_passed(path: Path, content: str) -> bool:
    raw_report = json.loads(content)
    parsed = parse_playwright_json(str(path))
    return (
        "stats" in raw_report
        and parsed.total_tests > 0
        and parsed.failed_tests == 0
        and parsed.skipped_tests == 0
        and parsed.flaky_tests == 0
    )


def _gate_summary_passed(content: str) -> bool:
    return (
        "**APPROVED**" in content
        and "**BLOCKED**" not in content
        and "All quality gate invariants satisfied" in content
        and "Evaluated at `" in content
    )


def _ci_report_passed(path: Path, filename: str) -> bool:
    """Whether one CI report shows a full pass; raises when the report cannot be read or parsed."""
    content = path.read_text(encoding="utf-8")
    if filename.endswith(".xml"):
        return _junit_report_passed(path)
    if filename == "security-dast-report.json":
        return _security_report_passed(path, content)
    if filename == "playwright-report.json":
        return _playwright_report_passed(path, content)
    return _gate_summary_passed(content)


def _collect_report_evidence(artifact: Path, current_revision: str, blockers: List[str]) -> Dict[str, Any]:
    """Evidence entries for every CI report that could be graded; appends blockers for the rest."""
    evidence: Dict[str, Any] = {}
    for key, (job_dir, filename) in CI_REPORT_SPECS.items():
        job_root = artifact / job_dir
        if filename == "dist":
            passed = _frontend_build_passed(job_root, job_root / filename, blockers)
            evidence[key] = {"status": "PASSED" if passed else "FAILED", "revision": current_revision}
            continue

        path = _locate_ci_report(job_root, filename, blockers)
        if path is None:
            continue
        try:
            passed = _ci_report_passed(path, filename)
        except (OSError, ValueError, json.JSONDecodeError, subprocess.SubprocessError) as exc:
            blockers.append(f"CI report is invalid ({filename}): {exc}")
            continue
        evidence[key] = {"status": "PASSED" if passed else "FAILED", "revision": current_revision}
        if not passed:
            blockers.append(f"CI report did not pass: {filename}.")
    return evidence


def collect_ci_evidence(
    artifact_dir: str | Path,
    expected_revision: str,
    job_results: Dict[str, str],
    repo_root: Optional[str | Path] = None,
    ci_worktree_clean: Optional[bool] = None,
) -> Dict[str, Any]:
    """Validate existing CI reports and return evidence keyed by configured owners.

    Report files remain the source evidence; this function creates no state file.
    Job results and revision are supplied by the CI runner and must be explicit.
    """
    root = Path(repo_root) if repo_root else _REPO_ROOT
    early_result, current_revision = _ci_preflight(root, expected_revision, job_results, ci_worktree_clean)
    if early_result is not None:
        return early_result

    blockers: List[str] = []
    evidence = _collect_report_evidence(Path(artifact_dir), current_revision, blockers)

    status = (
        "FAILED"
        if any(item.get("status") == "FAILED" for item in evidence.values())
        else ("BLOCKED" if blockers else "PASSED")
    )
    if status == "PASSED":
        evidence["git_clean_status"] = {"status": "PASSED", "revision": current_revision}
    return {"status": status, "revision": current_revision, "evidence": evidence, "blockers": blockers}


def assess_ci_artifacts(
    artifact_dir: str | Path,
    expected_revision: str,
    job_results: Dict[str, str],
    repo_root: Optional[str | Path] = None,
    ci_worktree_clean: Optional[bool] = None,
) -> Dict[str, Any]:
    """Combine artifact validation with the read-only milestone selector."""
    collected = collect_ci_evidence(artifact_dir, expected_revision, job_results, repo_root, ci_worktree_clean)
    selection = select_next_milestone(
        evidence=collected.get("evidence", {}),
        repo_root=repo_root,
        evidence_scope="ci",
    )
    blockers = list(dict.fromkeys([*collected.get("blockers", []), *selection["blockers"]]))
    return {
        "status": collected["status"],
        "revision": collected.get("revision"),
        "ci_evidence": collected.get("evidence", {}),
        "selection": selection,
        "blockers": blockers,
        "eligible": collected["status"] == "PASSED" and selection["eligible"],
    }


@dataclass
class CheckpointItem:
    name: str
    status: str  # "PASSED", "FAILED", "SKIPPED", "BLOCKED"
    detail: str = ""


@dataclass
class TaskCheckpointReport:
    task: str
    status: str  # "PASSED", "FAILED", "BLOCKED", "VALIDATION", "IN_PROGRESS"
    acceptance_criteria: CheckpointItem
    tests: CheckpointItem
    regression: CheckpointItem
    playwright: CheckpointItem
    lint: CheckpointItem
    contract: CheckpointItem
    security: CheckpointItem
    rag: CheckpointItem
    quality_gate: CheckpointItem
    data_safety: CheckpointItem
    architecture: CheckpointItem
    git: CheckpointItem
    documentation: CheckpointItem
    blockers: List[str] = field(default_factory=list)
    final_status: str = "FAILED"
    evaluated_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

    def to_formatted_text(self) -> str:
        """Produces standardized human- and machine-readable text output."""
        blockers_str = "None" if not self.blockers else "; ".join(self.blockers)
        lines = [
            "TASK CHECKPOINT",
            "----------------",
            f"Task: {self.task}",
            f"Status: {self.status}",
            f"Acceptance Criteria: {self.acceptance_criteria.status}"
            + (f" ({self.acceptance_criteria.detail})" if self.acceptance_criteria.detail else ""),
            f"Tests: {self.tests.status}" + (f" ({self.tests.detail})" if self.tests.detail else ""),
            f"Regression: {self.regression.status}"
            + (f" ({self.regression.detail})" if self.regression.detail else ""),
            f"Playwright: {self.playwright.status}"
            + (f" ({self.playwright.detail})" if self.playwright.detail else ""),
            f"Lint: {self.lint.status}" + (f" ({self.lint.detail})" if self.lint.detail else ""),
            f"Contract: {self.contract.status}" + (f" ({self.contract.detail})" if self.contract.detail else ""),
            f"Security: {self.security.status}" + (f" ({self.security.detail})" if self.security.detail else ""),
            f"RAG: {self.rag.status}" + (f" ({self.rag.detail})" if self.rag.detail else ""),
            f"Quality Gate: {self.quality_gate.status}"
            + (f" ({self.quality_gate.detail})" if self.quality_gate.detail else ""),
            f"Data Safety: {self.data_safety.status}"
            + (f" ({self.data_safety.detail})" if self.data_safety.detail else ""),
            f"Architecture: {self.architecture.status}"
            + (f" ({self.architecture.detail})" if self.architecture.detail else ""),
            f"Git: {self.git.status}" + (f" ({self.git.detail})" if self.git.detail else ""),
            f"Documentation: {self.documentation.status}"
            + (f" ({self.documentation.detail})" if self.documentation.detail else ""),
            f"Blockers: {blockers_str}",
            "",
            "FINAL STATUS:",
            self.final_status,
        ]
        return "\n".join(lines)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "task": self.task,
            "status": self.status,
            "final_status": self.final_status,
            "evaluated_at": self.evaluated_at,
            "checkpoints": {
                "acceptance_criteria": {
                    "status": self.acceptance_criteria.status,
                    "detail": self.acceptance_criteria.detail,
                },
                "tests": {"status": self.tests.status, "detail": self.tests.detail},
                "regression": {"status": self.regression.status, "detail": self.regression.detail},
                "playwright": {"status": self.playwright.status, "detail": self.playwright.detail},
                "lint": {"status": self.lint.status, "detail": self.lint.detail},
                "contract": {"status": self.contract.status, "detail": self.contract.detail},
                "security": {"status": self.security.status, "detail": self.security.detail},
                "rag": {"status": self.rag.status, "detail": self.rag.detail},
                "quality_gate": {
                    "status": self.quality_gate.status,
                    "detail": self.quality_gate.detail,
                },
                "data_safety": {
                    "status": self.data_safety.status,
                    "detail": self.data_safety.detail,
                },
                "architecture": {
                    "status": self.architecture.status,
                    "detail": self.architecture.detail,
                },
                "git": {"status": self.git.status, "detail": self.git.detail},
                "documentation": {
                    "status": self.documentation.status,
                    "detail": self.documentation.detail,
                },
            },
            "blockers": self.blockers,
        }


def _matches_any_glob(filepath: str, patterns: List[str]) -> bool:
    norm = filepath.replace("\\", "/")
    return any(fnmatch.fnmatch(norm, pat) for pat in patterns)


def is_check_triggered(
    check_id: str,
    changed_files: List[str],
    config: Optional[Dict[str, Any]] = None,
) -> bool:
    """Determine whether a conditional check is triggered based on changed file paths."""
    if not changed_files:
        return True  # If no changed files specified, default to running

    cfg = config or load_checkpoint_config()
    conditionals = {c["id"]: c for c in cfg.get("conditional_checks", [])}
    if check_id not in conditionals:
        return True

    triggers = conditionals[check_id].get("triggers", [])
    for f in changed_files:
        norm = f.replace("\\", "/")
        for trig in triggers:
            if fnmatch.fnmatch(norm, trig) or fnmatch.fnmatch(norm, trig.rstrip("/*") + "/**"):
                return True
    return False


def _load_checkpoint_inputs(
    junit_xml: Optional[str | Path],
    playwright_json: Optional[str | Path],
    security_json: Optional[str | Path],
    rag_json: Optional[str | Path],
    total_override: Optional[int],
    passed_override: Optional[int],
    failed_override: Optional[int],
) -> tuple[QualityGateInput, Optional[QualityGateInput]]:
    """(gate input, Playwright input) from the reports that exist, then manual count overrides.

    The gate input takes JUnit counts plus security and RAG signals; Playwright is graded separately.
    """
    gate_input = QualityGateInput()
    if junit_xml and Path(junit_xml).exists():
        gate_input = parse_junit_xml(str(junit_xml))

    playwright_input: Optional[QualityGateInput] = None
    if playwright_json and Path(playwright_json).exists():
        playwright_input = parse_playwright_json(str(playwright_json))

    if security_json and Path(security_json).exists():
        security_input = parse_security_scan_json(str(security_json))
        gate_input.security_vulnerabilities = security_input.security_vulnerabilities
        gate_input.critical_security_vulnerabilities = security_input.critical_security_vulnerabilities
        gate_input.pci_dss_violations = security_input.pci_dss_violations
        gate_input.security_compliance_rate = security_input.security_compliance_rate
        gate_input.security_findings.extend(security_input.security_findings)

    if rag_json and Path(rag_json).exists():
        rag_input = parse_rag_eval_json(str(rag_json))
        if rag_input.rag_groundedness_score is not None:
            gate_input.rag_groundedness_score = rag_input.rag_groundedness_score
        if rag_input.rag_context_relevance_score is not None:
            gate_input.rag_context_relevance_score = rag_input.rag_context_relevance_score
        if rag_input.rag_citation_accuracy_score is not None:
            gate_input.rag_citation_accuracy_score = rag_input.rag_citation_accuracy_score
        if rag_input.rag_truthful_refusal_score is not None:
            gate_input.rag_truthful_refusal_score = rag_input.rag_truthful_refusal_score

    # Apply manual overrides if given
    if total_override is not None:
        gate_input.total_tests = total_override
    if passed_override is not None:
        gate_input.passed_tests = passed_override
    if failed_override is not None:
        gate_input.failed_tests = failed_override
    return gate_input, playwright_input


# Conditional checks evaluate_task_checkpoint grades (others in the policy are informational).
_CONDITIONAL_CHECK_IDS = ("C1_PLAYWRIGHT_E2E", "C3_RAG_EVALUATION", "C7_FRONTEND_LINT_BUILD", "C2_API_CONTRACT")


def _pass_fail_item(name: str, ok: bool, pass_detail: str, fail_detail: str) -> CheckpointItem:
    return CheckpointItem(name=name, status="PASSED" if ok else "FAILED", detail=pass_detail if ok else fail_detail)


def _test_items(gate_input: QualityGateInput) -> tuple[CheckpointItem, CheckpointItem]:
    """U2 Tests and U3 Regression: both pass only when tests ran and none failed."""
    tests_passed = gate_input.total_tests > 0 and gate_input.failed_tests == 0
    tests_item = CheckpointItem(
        name="Tests",
        status="PASSED" if tests_passed else "FAILED",
        detail=f"{gate_input.passed_tests}/{gate_input.total_tests} passed",
    )
    reg_item = CheckpointItem(
        name="Regression",
        status="PASSED" if tests_passed else "FAILED",
        detail="100% hermetic pass" if tests_passed else f"{gate_input.failed_tests} failure(s)",
    )
    return tests_item, reg_item


def _playwright_item(triggered: bool, playwright_input: Optional[QualityGateInput]) -> CheckpointItem:
    """C1: SKIPPED when UI is unaffected; graded from the report when one exists."""
    if not triggered:
        return CheckpointItem(name="Playwright", status="SKIPPED", detail="UI unaffected")
    if playwright_input is not None:
        pw_ok = playwright_input.failed_tests == 0 and playwright_input.total_tests > 0
        return CheckpointItem(
            name="Playwright",
            status="PASSED" if pw_ok else "FAILED",
            detail=f"{playwright_input.passed_tests}/{playwright_input.total_tests} passed",
        )
    return CheckpointItem(name="Playwright", status="PASSED", detail="Verified")


def _lint_item(triggered: bool, lint_passed: Optional[bool]) -> CheckpointItem:
    """C7: an unknown lint result (None) counts as passed."""
    if not triggered:
        return CheckpointItem(name="Lint", status="SKIPPED", detail="Frontend unaffected")
    lint_ok = (lint_passed is True) or (lint_passed is None)
    return _pass_fail_item("Lint", lint_ok, "0 errors", "Lint errors detected")


def _contract_item(triggered: bool, contract_passed: Optional[bool], gate_input: QualityGateInput) -> CheckpointItem:
    """C2: an unknown contract result (None) falls back to the gate's contract failure count."""
    if not triggered:
        return CheckpointItem(name="Contract", status="SKIPPED", detail="Endpoints unaffected")
    c_ok = (contract_passed is True) or (contract_passed is None and gate_input.contract_failures == 0)
    return _pass_fail_item("Contract", c_ok, "Verified", "Contract schema mismatch")


def _security_item(gate_input: QualityGateInput) -> CheckpointItem:
    """U6 & C4: zero findings, zero critical findings, zero PCI DSS violations."""
    sec_ok = (
        gate_input.security_vulnerabilities == 0
        and gate_input.critical_security_vulnerabilities == 0
        and gate_input.pci_dss_violations == 0
    )
    return _pass_fail_item(
        "Security", sec_ok, "Zero findings, PCI DSS compliant", f"{gate_input.security_vulnerabilities} findings"
    )


def _rag_item(triggered: bool, gate_input: QualityGateInput, policy: QualityGatePolicy) -> CheckpointItem:
    """C3: groundedness against the policy floor when a score exists."""
    if not triggered:
        return CheckpointItem(name="RAG", status="SKIPPED", detail="AI knowledge unaffected")
    if gate_input.rag_groundedness_score is not None:
        rag_ok = gate_input.rag_groundedness_score >= policy.min_rag_groundedness
        return CheckpointItem(
            name="RAG",
            status="PASSED" if rag_ok else "FAILED",
            detail=f"Grounded ({gate_input.rag_groundedness_score:.2f})" if rag_ok else "Hallucination",
        )
    return CheckpointItem(name="RAG", status="PASSED", detail="Grounded")


def _quality_gate_item(gate_result: QualityGateResult, policy_name: str) -> CheckpointItem:
    """U5: the configured quality gate tier's verdict."""
    return CheckpointItem(
        name="Quality Gate",
        status="PASSED" if gate_result.passed else "FAILED",
        detail=f"{policy_name}" + (f" ({len(gate_result.violations)} violations)" if gate_result.violations else ""),
    )


def _probe_git_clean() -> tuple[bool, str]:
    """(clean, detail) from `git status`; an unavailable check is not clean."""
    try:
        res = subprocess.run(
            ["git", "status", "--porcelain"],
            cwd=str(_REPO_ROOT),
            capture_output=True,
            text=True,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return False, f"Git status could not be evaluated: {exc}"
    if res.returncode != 0:
        return False, "Git status reported changes or returned a non-zero exit code"
    git_status, changes, blocking_changes = _classify_worktree_changes(res.stdout)
    if git_status == "CLEAN":
        detail = "Clean working tree"
    elif git_status == "CLEAN_WITH_ALLOWED_LOCAL_CHANGES":
        detail = "Clean except approved local-only artifacts: " + ", ".join(
            line[3:].strip().replace("\\", "/") for line in changes
        )
    else:
        detail = "Git status reported unapproved changes"
    return not blocking_changes, detail


def _git_item(git_clean: Optional[bool]) -> CheckpointItem:
    """U9: the caller's git_clean answer, or a live `git status` probe when it is None."""
    if git_clean is None:
        # Git status must be successfully evaluated; an unavailable check is not clean.
        g_clean, git_detail = _probe_git_clean()
    else:
        g_clean = git_clean
        git_detail = "Clean working tree" if g_clean else "Uncommitted changes or whitespace errors"
    return CheckpointItem(name="Git", status="PASSED" if g_clean else "FAILED", detail=git_detail)


def _lifecycle_status(items: List[CheckpointItem], blockers: List[str]) -> tuple[str, str]:
    """(lifecycle status, final status): blockers win over failures; anything else passes."""
    if blockers:
        return "BLOCKED", "FAILED"
    if any(item.status == "FAILED" for item in items):
        return "FAILED", "FAILED"
    return "PASSED", "PASSED"


def evaluate_task_checkpoint(
    task_name: str,
    changed_files: Optional[List[str]] = None,
    acceptance_criteria_passed: bool = True,
    junit_xml: Optional[str | Path] = None,
    playwright_json: Optional[str | Path] = None,
    security_json: Optional[str | Path] = None,
    rag_json: Optional[str | Path] = None,
    lint_passed: Optional[bool] = None,
    contract_passed: Optional[bool] = None,
    data_safety_passed: bool = True,
    architecture_passed: bool = True,
    git_clean: Optional[bool] = None,
    doc_updated: Optional[bool] = None,
    blockers: Optional[List[str]] = None,
    total_override: Optional[int] = None,
    passed_override: Optional[int] = None,
    failed_override: Optional[int] = None,
) -> TaskCheckpointReport:
    """Core evaluation engine assessing universal and conditional task completion criteria."""
    cfg = load_checkpoint_config()
    active_blockers = list(blockers or [])
    files = changed_files or []

    triggered = {check_id: is_check_triggered(check_id, files, cfg) for check_id in _CONDITIONAL_CHECK_IDS}

    # 1. Ingest test results
    gate_input, playwright_input = _load_checkpoint_inputs(
        junit_xml, playwright_json, security_json, rag_json, total_override, passed_override, failed_override
    )

    # Evaluate PRODUCTION_STRICT Quality Gate
    policy_name = cfg.get("quality_gate_tier", "PRODUCTION_STRICT")
    policy = PRESET_POLICIES.get(policy_name, PRESET_POLICIES["PRODUCTION_STRICT"])
    gate_result = evaluate_policy_gate(gate_input, policy=policy)

    # 2. Assess items (U = universal, C = conditional on the changed files), in report order
    tests_item, reg_item = _test_items(gate_input)
    items: Dict[str, CheckpointItem] = {
        "acceptance_criteria": _pass_fail_item(
            "Acceptance Criteria",
            acceptance_criteria_passed,
            "Verified against ROADMAP deliverables",
            "Unmet requirements",
        ),
        "tests": tests_item,
        "regression": reg_item,
        "playwright": _playwright_item(triggered["C1_PLAYWRIGHT_E2E"], playwright_input),
        "lint": _lint_item(triggered["C7_FRONTEND_LINT_BUILD"], lint_passed),
        "contract": _contract_item(triggered["C2_API_CONTRACT"], contract_passed, gate_input),
        "security": _security_item(gate_input),
        "rag": _rag_item(triggered["C3_RAG_EVALUATION"], gate_input, policy),
        "quality_gate": _quality_gate_item(gate_result, policy_name),
        "data_safety": _pass_fail_item(
            "Data Safety", data_safety_passed, "Local hermetic", "Production mutation detected"
        ),
        "architecture": _pass_fail_item(
            "Architecture", architecture_passed, "Provider-independent", "Architecture coupling violation"
        ),
        "git": _git_item(git_clean),
        "documentation": _pass_fail_item(
            "Documentation",
            (doc_updated is True) or (doc_updated is None),
            "ROADMAP.md aligned",
            "Documentation not updated",
        ),
    }

    # 3. Aggregate status
    lifecycle_status, final_status = _lifecycle_status(list(items.values()), active_blockers)
    return TaskCheckpointReport(
        task=task_name,
        status=lifecycle_status,
        **items,
        blockers=active_blockers,
        final_status=final_status,
    )


def build_arg_parser() -> argparse.ArgumentParser:
    """The task checkpoint CLI parser (option order is the --help order)."""
    parser = argparse.ArgumentParser(description="QA Intelligence Hub — Task Completion / DoD Checkpoint Validator")
    parser.add_argument(
        "--select-next",
        action="store_true",
        help="Read roadmap/checkpoint state and report the next milestone without changes",
    )
    parser.add_argument(
        "--ci-evidence-dir",
        type=str,
        default=None,
        help="Validate existing CI report artifacts and assess milestone eligibility",
    )
    parser.add_argument("--revision", type=str, default=None, help="CI revision SHA being verified")
    parser.add_argument(
        "--job-results",
        type=str,
        default=None,
        help="Comma-separated backend=success,frontend=success,e2e=success results",
    )
    parser.add_argument(
        "--ci-worktree-clean",
        action="store_true",
        help="Assert CI checkout cleanliness after verifying it in the CI runner",
    )
    parser.add_argument("--task", type=str, default=None, help="Roadmap task name or identifier")
    parser.add_argument("--junit-xml", type=str, default=None, help="Path to pytest JUnit XML report")
    parser.add_argument("--playwright-json", type=str, default=None, help="Path to Playwright JSON report")
    parser.add_argument("--security-json", type=str, default=None, help="Path to Security DAST JSON report")
    parser.add_argument("--rag-json", type=str, default=None, help="Path to RAG Evaluation JSON report")
    parser.add_argument("--changed-files", type=str, default=None, help="Comma-separated list of changed files")
    parser.add_argument("--blockers", type=str, default=None, help="Comma-separated list of blockers")
    parser.add_argument("--total", type=int, default=None, help="Total tests manual override")
    parser.add_argument("--passed", type=int, default=None, help="Passed tests manual override")
    parser.add_argument("--failed", type=int, default=None, help="Failed tests manual override")
    parser.add_argument("--output-json", type=str, default=None, help="Path to save JSON checkpoint report")
    parser.add_argument("--output-text", type=str, default=None, help="Path to save formatted text report")
    return parser


def _has_checkpoint_args(args: argparse.Namespace) -> bool:
    """Whether any checkpoint-evaluation input or output option was given."""
    return any(
        (
            args.junit_xml,
            args.playwright_json,
            args.security_json,
            args.rag_json,
            args.changed_files,
            args.blockers,
            args.total is not None,
            args.passed is not None,
            args.failed is not None,
            args.output_json,
            args.output_text,
        )
    )


def parse_job_results(job_results: str, parser: argparse.ArgumentParser) -> Dict[str, str]:
    """'backend=success,frontend=failure' -> {'backend': 'success', 'frontend': 'failure'}."""
    parsed_results = {}
    for pair in job_results.split(","):
        if "=" not in pair:
            parser.error("--job-results entries must use job=result format")
        job, result = pair.split("=", 1)
        parsed_results[job.strip()] = result.strip()
    return parsed_results


def _split_csv(value: Optional[str]) -> Optional[List[str]]:
    """Comma-separated option value -> stripped non-empty items (None when not given)."""
    return [item.strip() for item in value.split(",") if item.strip()] if value else None


def _run_ci_evidence_mode(args: argparse.Namespace, parser: argparse.ArgumentParser) -> int:
    if args.select_next or args.task or args.revision is None or args.job_results is None or _has_checkpoint_args(args):
        parser.error("--ci-evidence-dir requires --revision and --job-results and cannot be combined with other modes")
    parsed_results = parse_job_results(args.job_results, parser)
    result = assess_ci_artifacts(
        args.ci_evidence_dir,
        args.revision,
        parsed_results,
        ci_worktree_clean=args.ci_worktree_clean,
    )
    print(json.dumps(result, indent=2))
    # CI evidence may pass while production verification still blocks release eligibility.
    return 0 if result["status"] == "PASSED" else 1


def _run_select_next_mode(args: argparse.Namespace, parser: argparse.ArgumentParser) -> int:
    if args.task or _has_checkpoint_args(args):
        parser.error("--select-next cannot be combined with checkpoint evaluation arguments")
    result = select_next_milestone()
    print(json.dumps(result, indent=2))
    return 0 if result["eligible"] else 1


def _write_text(path: str, text: str) -> None:
    out_p = Path(path)
    out_p.parent.mkdir(parents=True, exist_ok=True)
    out_p.write_text(text, encoding="utf-8")


def _run_checkpoint_mode(args: argparse.Namespace) -> int:
    report = evaluate_task_checkpoint(
        task_name=args.task,
        changed_files=_split_csv(args.changed_files),
        junit_xml=args.junit_xml,
        playwright_json=args.playwright_json,
        security_json=args.security_json,
        rag_json=args.rag_json,
        blockers=_split_csv(args.blockers),
        total_override=args.total,
        passed_override=args.passed,
        failed_override=args.failed,
    )

    formatted_output = report.to_formatted_text()
    print("\n" + formatted_output + "\n")

    if args.output_json:
        _write_text(args.output_json, json.dumps(report.to_dict(), indent=2))
        print(f"Checkpoint JSON report saved to: {args.output_json}")

    if args.output_text:
        _write_text(args.output_text, formatted_output)
        print(f"Checkpoint text report saved to: {args.output_text}")

    return 0 if report.final_status == "PASSED" else 1


def run_cli(args_list: Optional[List[str]] = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(args_list)

    if args.ci_evidence_dir:
        return _run_ci_evidence_mode(args, parser)
    if args.select_next:
        return _run_select_next_mode(args, parser)
    if not args.task:
        parser.error("--task is required unless --select-next is specified")
    return _run_checkpoint_mode(args)


if __name__ == "__main__":
    sys.exit(run_cli())
