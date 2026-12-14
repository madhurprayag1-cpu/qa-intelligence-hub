"""Quality Gate CLI & PR Governance Evaluator.

Adheres to AGENTS.md Section 23 & 24:
- Evaluates CI test reports (JUnit XML, Playwright JSON) and multi-signal telemetry
- Enforces configurable release policies (PRODUCTION_STRICT, STAGING_STANDARD, DEV_PR_FAST)
- Formats rich GitHub PR markdown reports
- Returns deterministic exit codes (0 = APPROVED, 1 = BLOCKED)
"""

import argparse
import json
import sys
from pathlib import Path
from typing import Optional

# Ensure parent directory is in sys.path
_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))
if str(_REPO_ROOT / "qa-engine") not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT / "qa-engine"))

from flaky_tests import flaky_on_revision, load_history, load_quarantine
from quality_gate import (
    PRESET_POLICIES,
    QualityGateInput,
    QualityGateResult,
    evaluate_policy_gate,
    parse_junit_xml,
    parse_playwright_json,
    parse_rag_eval_json,
    parse_security_scan_json,
)

# Ensure Windows stdout prints UTF-8 emojis without charmap encoding errors
if sys.stdout and hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass


def _format_rag_row(
    label: str,
    score: Optional[float],
    min_threshold: float,
    pass_label: str = "Pass",
    fail_label: str = "Fail",
) -> str:
    if score is None:
        return f"| **{label}** | `N/A` | >= {min_threshold:.2f} | ⚪ N/A |"
    passed = score >= min_threshold
    status = f"✅ {pass_label}" if passed else f"❌ {fail_label}"
    return f"| **{label}** | `{score:.2f}` | >= {min_threshold:.2f} | {status} |"


def _format_traceability_row(gaps: Optional[list], threshold: int) -> str:
    if gaps is None:
        return f"| **Untested High-Risk Requirements** | `N/A` | <= {threshold} | ➖ Not evaluated |"
    status = "✅ Traced" if len(gaps) <= threshold else "❌ Gap"
    return f"| **Untested High-Risk Requirements** | `{len(gaps)}` | <= {threshold} | {status} |"


def _format_mutation_row(score: Optional[float], threshold: float, problems: int) -> str:
    if score is None and not problems:
        return f"| **Mutation Score** | `N/A` | >= {threshold:.1%} | ➖ Not evaluated |"
    shown = "N/A" if score is None else f"{score:.1%}"
    passed = score is not None and score >= threshold and not problems
    status = "✅ Tests catch bugs" if passed else "❌ Weak tests"
    return f"| **Mutation Score** | `{shown}` | >= {threshold:.1%} | {status} |"


def generate_pr_markdown_report(result: QualityGateResult) -> str:
    """Formats an executive GitHub Flavored Markdown comment for Pull Requests."""
    verdict_badge = "🟢 **APPROVED**" if result.passed else "🔴 **BLOCKED**"
    headline = (
        "### 🛡️ Release Quality Gate: "
        + verdict_badge
        + f" (`{result.policy_name}` Policy)"
    )

    policy = PRESET_POLICIES.get(result.policy_name, PRESET_POLICIES["PRODUCTION_STRICT"])

    grounded_val = result.signals.get("rag_groundedness_score")
    relevance_val = result.signals.get("rag_context_relevance_score")
    citations_val = result.signals.get("rag_citation_accuracy_score")
    refusal_val = result.signals.get("rag_truthful_refusal_score")

    rag_grounded_row = _format_rag_row(
        "RAG Groundedness",
        grounded_val,
        policy.min_rag_groundedness,
        pass_label="Grounded",
        fail_label="Hallucination",
    )
    rag_relevance_row = _format_rag_row(
        "Context Relevance",
        relevance_val,
        policy.min_rag_context_relevance,
        pass_label="Relevant",
        fail_label="Noisy/Irrelevant",
    )
    rag_citation_row = _format_rag_row(
        "Citation Accuracy",
        citations_val,
        policy.min_rag_citation_accuracy,
        pass_label="Accurate",
        fail_label="Fabricated/Uncited",
    )
    rag_refusal_row = _format_rag_row(
        "Truthful Refusal",
        refusal_val,
        policy.min_rag_truthful_refusal,
        pass_label="Truthful",
        fail_label="Untruthful Refusal",
    )

    sec_vulns = result.signals.get("security_vulnerabilities", 0)
    crit_sec = result.signals.get("critical_security_vulnerabilities", 0)
    pci_sec = result.signals.get("pci_dss_violations", 0)

    flaky_count = result.signals.get("flaky_tests", 0)
    flaky_ids = result.signals.get("flaky_test_ids", [])
    quarantined_flaky = result.signals.get("quarantined_flaky_test_ids", [])

    summary_table = f"""
| Metric | Result | Target / Threshold | Status |
| :--- | :--- | :--- | :--- |
| **Pass Rate** | `{result.pass_rate:.1%}` ({result.passed_tests}/{result.total}) | >= {policy.min_pass_rate:.1%} | {"✅ Pass" if result.failure_rate == 0 else "❌ Fail"} |
| **Failed Tests** | `{result.failed_tests}` | 0 | {"✅ Pass" if result.failed_tests == 0 else "❌ Fail"} |
| **Critical Defects** | `{result.signals.get('critical_defects', 0)}` | 0 | {"✅ None" if result.signals.get('critical_defects', 0) == 0 else "❌ Critical"} |
| **Contract Failures** | `{result.signals.get('contract_failures', 0)}` | 0 | {"✅ Verified" if result.signals.get('contract_failures', 0) == 0 else "❌ Broken"} |
| **Security Findings** | `{sec_vulns}` | 0 | {"✅ Secure" if sec_vulns == 0 else "❌ Finding"} |
| **Critical OWASP Flaws** | `{crit_sec}` | 0 | {"✅ None" if crit_sec == 0 else "❌ Critical Flaw"} |
| **PCI DSS Violations** | `{pci_sec}` | 0 | {"✅ Masked / Compliant" if pci_sec == 0 else "❌ Unmasked Card Data"} |
| **Flaky Tests** | `{flaky_count}` ({len(quarantined_flaky)} quarantined) | <= {policy.max_flaky_tests} | {"✅ Stable" if flaky_count == 0 else "⚠️ Flaky"} |
{_format_traceability_row(result.signals.get("untested_high_risk_requirements"), policy.max_untested_high_risk_requirements)}
{_format_mutation_row(result.signals.get("mutation_score"), policy.min_mutation_score, len(result.signals.get("mutation_regressions", [])) + len(result.signals.get("mutation_errors", [])))}
{rag_grounded_row}
{rag_relevance_row}
{rag_citation_row}
{rag_refusal_row}
"""

    security_details_section = ""
    findings = result.signals.get("security_findings", [])
    if findings:
        security_details_section = "\n#### 🛡️ Security DAST & PCI DSS Audit Findings:\n"
        for idx, f in enumerate(findings[:10], 1):
            category = f.get("category", "VULNERABILITY")
            severity = f.get("severity", "HIGH")
            loc = f.get("location", "payload")
            desc = f.get("description", "")
            remed = f.get("remediation", "")
            security_details_section += (
                f"{idx}. **[{severity}] {category}** (`{loc}`): {desc}\n"
                f"   - *Remediation*: {remed}\n"
            )
        if len(findings) > 10:
            security_details_section += f"\n*...and {len(findings) - 10} more findings.*"

    flaky_section = ""
    if flaky_ids:
        honored = result.signals.get("quarantine_honored", False)
        flaky_section = "\n#### 🔁 Flaky Tests (retry pass, or pass and fail on the same revision):\n"
        for test_id in flaky_ids[:20]:
            if test_id in quarantined_flaky:
                note = "quarantined"
            elif honored:
                note = "**not quarantined**"
            else:
                note = "counted: this policy does not honor quarantine"
            flaky_section += f"- `{test_id}` ({note})\n"
        if len(flaky_ids) > 20:
            flaky_section += f"\n*...and {len(flaky_ids) - 20} more flaky tests.*\n"

    violations_section = ""
    if result.violations:
        violations_section = "\n#### ⚠️ Policy Violations Detected:\n"
        for v in result.violations:
            violations_section += f"- ❌ {v}\n"
    else:
        violations_section = "\n> [!NOTE]\n> All quality gate invariants satisfied. Release candidate meets promotion standards.\n"

    footer = f"\n*Evaluated at `{result.evaluated_at}` by QA Intelligence Governance Engine.*"
    return f"{headline}\n{summary_table}\n{security_details_section}\n{flaky_section}\n{violations_section}\n{footer}\n"


def parse_traceability_json(path: str) -> tuple[list[str], list[str]]:
    """(['REQ-X (HIGH): NO TESTS', ...], [errors]) from a traceability.py JSON report."""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    gaps = [f"{g['id']} ({g['risk']}): {g['status']}" for g in data.get("gaps", [])]
    errors = [str(e) for e in data.get("errors", [])]
    if data.get("passed") is False and not (gaps or errors):
        # Fail closed: a report that says it failed is never approved, even
        # when the reason is not in gaps/errors.
        errors = [str(b) for b in data.get("blocking", [])] or ["report marked as failed"]
    return gaps, errors


def parse_mutation_json(path: str) -> tuple[Optional[float], list[str], list[str]]:
    """(overall score, module regressions, errors) from a mutation_gate.py report."""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    score = data.get("score")
    regressions = [str(r) for r in data.get("regressions", [])]
    errors = [str(e) for e in data.get("errors", [])]
    if data.get("passed") is False and not (regressions or errors):
        errors = ["report marked as failed"]  # fail closed, as for traceability
    if data.get("modules") and score is None and not errors:
        errors = ["report has mutated modules but no score"]
    return (None if score is None else float(score)), regressions, errors


def run_cli(args_list: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="QA Intelligence Hub — Multi-Signal Release Quality Gate Evaluator"
    )
    parser.add_argument(
        "--policy",
        choices=list(PRESET_POLICIES.keys()),
        default="PRODUCTION_STRICT",
        help="Quality policy tier to enforce",
    )
    parser.add_argument(
        "--junit-xml",
        type=str,
        default=None,
        help="Path to pytest JUnit XML report file",
    )
    parser.add_argument(
        "--playwright-json",
        type=str,
        default=None,
        help="Path to Playwright test results JSON file",
    )
    parser.add_argument(
        "--rag-json",
        type=str,
        default=None,
        help="Path to RAG evaluation benchmark JSON file",
    )
    parser.add_argument(
        "--total",
        type=int,
        default=None,
        help="Manual override: total tests run",
    )
    parser.add_argument(
        "--passed",
        type=int,
        default=None,
        help="Manual override: passed tests count",
    )
    parser.add_argument(
        "--failed",
        type=int,
        default=None,
        help="Manual override: failed tests count",
    )
    parser.add_argument(
        "--critical-defects",
        type=int,
        default=0,
        help="Number of active critical defects",
    )
    parser.add_argument(
        "--contract-failures",
        type=int,
        default=0,
        help="Number of API schema contract failures",
    )
    parser.add_argument(
        "--security-findings",
        type=int,
        default=0,
        help="Number of security findings",
    )
    parser.add_argument(
        "--task-checkpoint",
        type=str,
        default=None,
        help="Execute Task Completion / DoD checkpoint verification for the specified task",
    )
    parser.add_argument(
        "--security-json",
        type=str,
        default=None,
        help="Path to security DAST report JSON file",
    )
    parser.add_argument(
        "--critical-security",
        type=int,
        default=None,
        help="Manual override: number of critical security findings",
    )
    parser.add_argument(
        "--pci-violations",
        type=int,
        default=None,
        help="Manual override: number of PCI DSS violations",
    )
    parser.add_argument(
        "--rag-score",
        "--rag-groundedness",
        dest="rag_groundedness",
        type=float,
        default=None,
        help="RAG groundedness score (0.0 to 1.0)",
    )
    parser.add_argument(
        "--rag-relevance",
        "--rag-context-relevance",
        dest="rag_relevance",
        type=float,
        default=None,
        help="RAG context relevance score (0.0 to 1.0)",
    )
    parser.add_argument(
        "--rag-citations",
        "--rag-citation-accuracy",
        dest="rag_citations",
        type=float,
        default=None,
        help="RAG citation accuracy score (0.0 to 1.0)",
    )
    parser.add_argument(
        "--rag-refusal",
        "--rag-truthful-refusal",
        dest="rag_refusal",
        type=float,
        default=None,
        help="RAG truthful refusal score (0.0 to 1.0)",
    )
    parser.add_argument(
        "--quarantine",
        type=str,
        default=None,
        help="Path to the flaky-test quarantine registry (.qa/quarantine.json). "
        "Invalid or expired entries block the gate; a missing file fails closed.",
    )
    parser.add_argument(
        "--flaky-history",
        type=str,
        default=None,
        help="Flaky-test history (qa-engine/flaky_tests.py record). With --revision, tests that "
        "flipped or retry-passed on that revision count as flaky, including pytest tests.",
    )
    parser.add_argument(
        "--revision",
        type=str,
        default=None,
        help="Revision whose runs in --flaky-history are checked for flaky tests",
    )
    parser.add_argument(
        "--traceability-json",
        type=str,
        default=None,
        help="Requirement traceability report (qa-engine/traceability.py --output-json). "
        "Its high-risk gaps count against max_untested_high_risk_requirements.",
    )
    parser.add_argument(
        "--mutation-json",
        type=str,
        default=None,
        help="Mutation testing report (qa-engine/mutation_gate.py report --output-json). "
        "Its overall score is checked against min_mutation_score; modules below their floor block.",
    )
    parser.add_argument(
        "--output-markdown",
        type=str,
        default=None,
        help="Path to write GitHub PR markdown comment report",
    )

    args = parser.parse_args(args_list)

    if args.task_checkpoint:
        from task_checkpoint import evaluate_task_checkpoint
        cp_report = evaluate_task_checkpoint(
            task_name=args.task_checkpoint,
            junit_xml=args.junit_xml,
            playwright_json=args.playwright_json,
            security_json=args.security_json,
            rag_json=args.rag_json,
            total_override=args.total,
            passed_override=args.passed,
            failed_override=args.failed,
        )
        print("\n" + cp_report.to_formatted_text() + "\n")
        if args.output_markdown:
            out_p = Path(args.output_markdown)
            out_p.parent.mkdir(parents=True, exist_ok=True)
            out_p.write_text(f"```text\n{cp_report.to_formatted_text()}\n```\n", encoding="utf-8")
        return 0 if cp_report.final_status == "PASSED" else 1

    # Ingest from reports if provided
    gate_input = QualityGateInput()
    if args.junit_xml and Path(args.junit_xml).exists():
        gate_input = parse_junit_xml(args.junit_xml)
    elif args.playwright_json and Path(args.playwright_json).exists():
        gate_input = parse_playwright_json(args.playwright_json)

    # Ingest from RAG benchmark JSON if provided
    if args.rag_json and Path(args.rag_json).exists():
        rag_input = parse_rag_eval_json(args.rag_json)
        if gate_input.total_tests == 0 and rag_input.total_tests > 0:
            gate_input.total_tests = rag_input.total_tests
            gate_input.passed_tests = rag_input.passed_tests
            gate_input.failed_tests = rag_input.failed_tests
            gate_input.skipped_tests = rag_input.skipped_tests
        if rag_input.rag_groundedness_score is not None:
            gate_input.rag_groundedness_score = rag_input.rag_groundedness_score
        if rag_input.rag_context_relevance_score is not None:
            gate_input.rag_context_relevance_score = rag_input.rag_context_relevance_score
        if rag_input.rag_citation_accuracy_score is not None:
            gate_input.rag_citation_accuracy_score = rag_input.rag_citation_accuracy_score
        if rag_input.rag_truthful_refusal_score is not None:
            gate_input.rag_truthful_refusal_score = rag_input.rag_truthful_refusal_score

    # Ingest from Security DAST JSON if provided
    if args.security_json and Path(args.security_json).exists():
        sec_input = parse_security_scan_json(args.security_json)
        gate_input.security_vulnerabilities = max(
            gate_input.security_vulnerabilities, sec_input.security_vulnerabilities
        )
        gate_input.critical_security_vulnerabilities = max(
            gate_input.critical_security_vulnerabilities, sec_input.critical_security_vulnerabilities
        )
        gate_input.pci_dss_violations = max(
            gate_input.pci_dss_violations, sec_input.pci_dss_violations
        )
        if sec_input.security_compliance_rate is not None:
            gate_input.security_compliance_rate = sec_input.security_compliance_rate
        gate_input.security_findings.extend(sec_input.security_findings)

    # Apply command-line overrides if given
    if args.total is not None:
        gate_input.total_tests = args.total
    if args.passed is not None:
        gate_input.passed_tests = args.passed
    if args.failed is not None:
        gate_input.failed_tests = args.failed

    gate_input.critical_defects = args.critical_defects
    gate_input.contract_failures = args.contract_failures
    if args.security_findings > 0 or gate_input.security_vulnerabilities == 0:
        gate_input.security_vulnerabilities = max(gate_input.security_vulnerabilities, args.security_findings)
    if args.critical_security is not None:
        gate_input.critical_security_vulnerabilities = args.critical_security
    if args.pci_violations is not None:
        gate_input.pci_dss_violations = args.pci_violations

    if args.rag_groundedness is not None:
        gate_input.rag_groundedness_score = args.rag_groundedness
    if args.rag_relevance is not None:
        gate_input.rag_context_relevance_score = args.rag_relevance
    if args.rag_citations is not None:
        gate_input.rag_citation_accuracy_score = args.rag_citations
    if args.rag_refusal is not None:
        gate_input.rag_truthful_refusal_score = args.rag_refusal

    if args.flaky_history:
        if not args.revision:
            parser.error("--flaky-history requires --revision")
        if not Path(args.flaky_history).is_file():
            # Fail closed: requested evidence that is missing is not "zero flakes".
            print(f"Quality gate BLOCKED: flaky history not found: {args.flaky_history}", file=sys.stderr)
            return 1
        history_ids = {s.test_id for s in flaky_on_revision(load_history(Path(args.flaky_history)), args.revision)}
        new_ids = sorted(history_ids - set(gate_input.flaky_test_ids))
        gate_input.flaky_test_ids = sorted(set(gate_input.flaky_test_ids) | history_ids)
        gate_input.flaky_tests += len(new_ids)

    if args.quarantine:
        check = load_quarantine(Path(args.quarantine))
        gate_input.quarantined_test_ids = sorted(check.active)
        gate_input.quarantine_errors = check.errors

    if args.traceability_json:
        if not Path(args.traceability_json).is_file():
            # Fail closed: requested evidence that is missing is not "no gaps".
            print(f"Quality gate BLOCKED: traceability report not found: {args.traceability_json}",
                  file=sys.stderr)
            return 1
        gaps, errors = parse_traceability_json(args.traceability_json)
        gate_input.untested_high_risk_requirements = gaps
        gate_input.traceability_errors = errors

    if args.mutation_json:
        if not Path(args.mutation_json).is_file():
            # Fail closed: requested evidence that is missing is not a pass.
            print(f"Quality gate BLOCKED: mutation report not found: {args.mutation_json}", file=sys.stderr)
            return 1
        score, regressions, errors = parse_mutation_json(args.mutation_json)
        gate_input.mutation_score = score
        gate_input.mutation_regressions = regressions
        gate_input.mutation_errors = errors

    # Evaluate
    policy = PRESET_POLICIES.get(args.policy, PRESET_POLICIES["PRODUCTION_STRICT"])
    result = evaluate_policy_gate(gate_input, policy=policy)

    markdown_report = generate_pr_markdown_report(result)

    if args.output_markdown:
        out_p = Path(args.output_markdown)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(markdown_report, encoding="utf-8")
        print(f"Quality gate PR report written to: {args.output_markdown}")

    print("\n" + markdown_report)

    return 0 if result.passed else 1


if __name__ == "__main__":
    sys.exit(run_cli())
