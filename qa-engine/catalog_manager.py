"""Master Capability Inventory Manager.

See docs/ENGINEERING_PRINCIPLES.md Sections 1-5 and 11-15:
- Canonical machine-readable test capability inventory
- Derives counts directly from the collected tests; one entry per collected case, so a
  parameterized test has one entry per parameter set
- The text of each entry (description, expected_result) is auto-generated from the test name
  and labelled so. It is not a hand-written test case
- Tags every capability with its domain (airline, healthcare, fintech, ecommerce, telecom, platform)
- Generates tests/catalog/master_catalog.json, the only catalog file; per-domain counts are in
  summary.by_domain, and a per-domain view is the capabilities filtered by their `domain` key
- Each capability contains:
    - id
    - domain
    - feature
    - layer
    - priority
    - test_type
    - description
    - preconditions
    - expected_result
    - automation_status
    - production_safe
    - evidence_requirement
    - source_test
    - current_status (computed from committed CI evidence, see below)

current_status is never hard-coded. It comes from the committed CI snapshot in
.qa/evidence (the only evidence pipeline):
    VERIFIED   - the latest CI snapshot has a passing record for this test
    FAILED     - the latest CI snapshot has a failing record for this test
    SKIPPED    - the latest CI snapshot recorded this test as skipped
    UNVERIFIED - the latest CI snapshot has no record for this test

Usage::

    python qa-engine/catalog_manager.py          # regenerate tests/catalog/master_catalog.json
    python qa-engine/catalog_manager.py --check  # exit 1 if the committed catalog is out of date

--check fails when the test inventory (pytest + Playwright collection) differs from
the committed catalog, or when an entry claims a status the committed evidence does
not support. An entry still marked UNVERIFIED after CI has since recorded it is
allowed (it understates, never overstates), so evidence-only refresh PRs pass.

Both commands collect from the repository root, whatever the current folder is. When the
collection is incomplete (a pytest error, or no Playwright tests because `npm ci` was not
run) both exit 1 and the committed catalog stays as it is.

Both commands print two numbers: catalog entries, and distinct tests with pytest
parameters collapsed. Run them without DATABASE_URL, as evidence-check.yml does: the
tests that are defined only on PostgreSQL are then not collected, so a CI run on
PostgreSQL has more cases than the catalog. Vitest tests are not in the catalog.
"""

import argparse
import configparser
import hashlib
import json
import re
import subprocess
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

_REPO_ROOT = Path(__file__).resolve().parent.parent
_DOMAINS = ("airline", "healthcare", "fintech", "ecommerce", "telecom", "platform")
UNVERIFIED = "UNVERIFIED"
# Starts description and expected_result, so that generated text is not read as a written test case.
AUTO_TEXT_LABEL = "Auto-generated from the test name"
_EVIDENCE_STATUS = {"PASS": "VERIFIED", "FAIL": "FAILED", "SKIPPED": "SKIPPED"}
_STATUS_KEYS = ("by_status", "status_source")
_DOC_LINK_NODE_PREFIX = "tests/unit/test_docs_links.py::test_relative_links_resolve["
# Public legacy IDs were allocated by position. Freeze these paths in their
# original ordinal order; additions and removals must never recycle those IDs.
_LEGACY_DOC_LINK_PATHS = (
    "AGENTS.md",
    "CLAUDE.md",
    "CODE_OF_CONDUCT.md",
    "CONTRIBUTING.md",
    "COVERAGE_MATRIX.md",
    "QUALITY_GATE.md",
    "README.md",
    "SECURITY.md",
    "SYSTEM_CONTEXT.md",
    "docs/AI_WORKFLOW.md",
    "docs/ALERTING.md",
    "docs/ARCHITECTURE.md",
    "docs/ARCHITECTURE_PRESENTATION.md",
    "docs/ASVS_MAPPING.md",
    "docs/BACKUP_RESTORE.md",
    "docs/BRANCH_CLEANUP.md",
    "docs/DAST.md",
    "docs/DB_MONITORING.md",
    "docs/DB_OWNER_STEPS.md",
    "docs/DEMO_WALKTHROUGH.md",
    "docs/DEPLOYMENT.md",
    "docs/ENGINEERING_PRINCIPLES.md",
    "docs/FDE_ONBOARD_A_DOMAIN.md",
    "docs/GOVERNANCE.md",
    "docs/INCIDENT_RUNBOOK.md",
    "docs/INTERVIEW_DEMO.md",
    "docs/INTERVIEW_QUESTIONS.md",
    "docs/LLM_EVAL.md",
    "docs/NIGHTLY_CHECKS.md",
    "docs/OBSERVABILITY_SETUP.md",
    "docs/PERFORMANCE.md",
    "docs/POST_DEPLOY_SMOKE.md",
    "docs/QA_VALUE_METRICS.md",
    "docs/QUALITY_METRICS.md",
    "docs/README.md",
    "docs/ROADMAP.md",
    "docs/SECURITY_ENDPOINT_INVENTORY.md",
    "docs/SECURITY_HEADERS.md",
    "docs/SLO.md",
    "docs/SUPPLY_CHAIN.md",
    "docs/TASK_COMPLETION_CHECKLIST.md",
    "docs/THREAT_MODEL.md",
    "docs/UPTIME_MONITORING.md",
    "docs/VERCEL_FIREWALL.md",
    "docs/archive/AUTONOMOUS_EXECUTION_STATUS.md",
    "docs/archive/RELEASE_EVIDENCE_2026-10-16.md",
    "docs/archive/RELEASE_EVIDENCE_2026-10-17.md",
    "docs/archive/RELEASE_EVIDENCE_2026-10-19.md",
    "docs/domain-extension-guide.md",
    "docs/releases/v0.1.0-draft.md",
    "docs/security/OWASP_LLM_TOP10.md",
)
_LEGACY_DOC_LINK_STEM = "CAP-PLT-TEST_RELATIVE_LINKS_RESOLVE_"
_LEGACY_DOC_LINK_IDS = {
    path: f"{_LEGACY_DOC_LINK_STEM}_{index}" if index else _LEGACY_DOC_LINK_STEM
    for index, path in enumerate(_LEGACY_DOC_LINK_PATHS)
}


def _docs_link_id(nodeid: str) -> Optional[str]:
    if not nodeid.startswith(_DOC_LINK_NODE_PREFIX) or not nodeid.endswith("]"):
        return None
    path = nodeid[len(_DOC_LINK_NODE_PREFIX) : -1]
    if path in _LEGACY_DOC_LINK_IDS:
        return _LEGACY_DOC_LINK_IDS[path]
    digest = hashlib.sha256(path.encode("utf-8")).hexdigest()[:32].upper()
    return f"CAP-PLT-DOC-LINK-V2-{digest}"


class CollectionError(RuntimeError):
    """Raised when the test inventory cannot be collected completely."""


@dataclass
class CapabilityItem:
    id: str
    domain: str
    feature: str
    layer: str
    priority: str
    test_type: str
    description: str
    preconditions: str
    expected_result: str
    automation_status: str
    production_safe: bool
    evidence_requirement: str
    source_test: str
    current_status: str


def classify_pytest_test(nodeid: str) -> CapabilityItem:
    """Classifies a pytest nodeid into a structured CapabilityItem."""
    file_path, test_func = nodeid.split("::", 1)
    file_path = file_path.replace("\\", "/")
    test_name = test_func.split("[")[0]

    # Determine domain
    if "healthcare" in file_path:
        domain = "healthcare"
    elif "fintech" in file_path:
        domain = "fintech"
    elif "ecommerce" in file_path:
        domain = "ecommerce"
    elif "telecom" in file_path:
        domain = "telecom"
    elif any(
        d in file_path
        for d in ["airlines", "airports", "bookings", "flights", "payments", "cancellation", "ancillaries"]
    ):
        domain = "airline"
    elif "test_defects.py" in file_path:
        domain = "airline"
    elif "test_multidomain_persistence.py" in file_path:
        if "ecommerce" in test_name:
            domain = "ecommerce"
        elif "fintech" in test_name:
            domain = "fintech"
        elif "healthcare" in test_name:
            domain = "healthcare"
        elif "telecom" in test_name:
            domain = "telecom"
        else:
            domain = "platform"
    else:
        domain = "platform"

    # Determine layer
    if file_path.startswith("backend/tests") or file_path.startswith("tests/api"):
        layer = "API"
    elif file_path.startswith("tests/database"):
        layer = "DATABASE"
    elif file_path.startswith("tests/contract"):
        layer = "CONTRACT"
    elif file_path.startswith("tests/security"):
        layer = "SECURITY"
    elif file_path.startswith("tests/performance"):
        layer = "PERFORMANCE"
    elif file_path.startswith("tests/ai"):
        layer = "AI_RAG"
    elif file_path.startswith("tests/agents"):
        layer = "AGENTS"
    elif file_path.startswith("tests/regression"):
        layer = "REGRESSION"
    elif file_path.startswith("tests/domains"):
        layer = "DOMAIN_PACK"
    elif file_path.startswith("tests/unit"):
        layer = "UNIT"
    else:
        layer = "CORE"

    # Determine feature & readable name
    feature_clean = test_name.replace("test_", "").replace("_", " ").title()
    prefix = {
        "airline": "AIR",
        "healthcare": "HC",
        "fintech": "FT",
        "ecommerce": "EC",
        "telecom": "TC",
        "platform": "PLT",
    }.get(domain, "GEN")

    # Hash or deterministic slug for unique ID
    safe_slug = re.sub(r"[^A-Za-z0-9]", "_", test_func).upper()
    cap_id = _docs_link_id(nodeid) or f"CAP-{prefix}-{safe_slug[:28]}"

    priority = (
        "CRITICAL"
        if any(k in test_name for k in ["defect", "security", "invariants", "gate", "payment", "isolation"])
        else "HIGH"
    )
    test_type = (
        "NEGATIVE"
        if any(k in test_name for k in ["fail", "error", "defect", "reject", "invalid", "violation"])
        else "FUNCTIONAL"
    )

    production_safe = not any(k in test_name for k in ["destructive", "mutation", "drop", "delete_all"])

    description = f"{AUTO_TEXT_LABEL}: {feature_clean} ({domain.upper()} domain, {layer} layer)."
    preconditions = "Hermetic test environment active, dependencies loaded, test fixtures initialized."
    expected_result = f"{AUTO_TEXT_LABEL}: the test for {feature_clean} passes."
    evidence_requirement = "Pytest execution report, test duration, assertion traces, status code."

    return CapabilityItem(
        id=cap_id,
        domain=domain,
        feature=feature_clean,
        layer=layer,
        priority=priority,
        test_type=test_type,
        description=description,
        preconditions=preconditions,
        expected_result=expected_result,
        automation_status="AUTOMATED",
        production_safe=production_safe,
        evidence_requirement=evidence_requirement,
        source_test=nodeid,
        current_status=UNVERIFIED,
    )


def classify_playwright_test(raw_line: str) -> Optional[CapabilityItem]:
    """Classifies a Playwright test line from `npx playwright test --list`."""
    if "[chromium]" not in raw_line:
        return None

    # Line format: [chromium] › spec_file.ts:line:col › Suite Name › Scenario Name
    # Normalize delimiter
    cleaned = raw_line.replace("\u203a", ">").replace("\ufffd", ">")
    parts = [p.strip() for p in cleaned.split(">")]
    if len(parts) < 3:
        return None

    spec_part = parts[1].strip()
    suite_part = parts[2].strip() if len(parts) > 2 else "E2E Suite"
    scenario_part = parts[3].strip() if len(parts) > 3 else parts[-1].strip()

    file_name = spec_part.split(":")[0].strip()

    if "booking_3ds" in file_name:
        domain = "airline"
    elif "ecommerce" in file_name:
        domain = "ecommerce"
    elif "fintech" in file_name:
        domain = "fintech"
    elif "healthcare" in file_name:
        domain = "healthcare"
    elif "telecom" in file_name:
        domain = "telecom"
    else:
        domain = "platform"

    prefix = {
        "airline": "AIR-UI",
        "healthcare": "HC-UI",
        "fintech": "FT-UI",
        "ecommerce": "EC-UI",
        "telecom": "TC-UI",
        "platform": "PLT-UI",
    }.get(domain, "UI")

    safe_scenario = re.sub(r"[^A-Za-z0-9]", "_", scenario_part).upper()
    cap_id = f"CAP-{prefix}-{safe_scenario[:26]}"

    return CapabilityItem(
        id=cap_id,
        domain=domain,
        feature=f"{suite_part}: {scenario_part}",
        layer="UI_E2E",
        priority="CRITICAL" if "defect" in scenario_part.lower() or "3ds" in scenario_part.lower() else "HIGH",
        test_type="E2E_JOURNEY",
        description=f"{AUTO_TEXT_LABEL}: Playwright browser test for {scenario_part}.",
        preconditions="React frontend running on :5173, FastAPI backend running on :8000, Chromium browser headless.",
        expected_result=f"{AUTO_TEXT_LABEL}: the browser test for {scenario_part} passes.",
        automation_status="AUTOMATED",
        production_safe=True,
        evidence_requirement="Playwright JSON execution artifact, screenshots on failure, trace ZIP on retry.",
        source_test=f"tests/ui/{spec_part} - {scenario_part}",
        current_status=UNVERIFIED,
    )


def _pytest_collect_args() -> List[str]:
    """Collect the ``testpaths`` of pytest.ini from the repository root.

    Without a path pytest collects from the current folder, for example only
    backend/tests when the API was started in backend/.
    """
    ini = _REPO_ROOT / "pytest.ini"
    config = configparser.ConfigParser(interpolation=None)
    config.read(ini, encoding="utf-8")
    paths = [str(_REPO_ROOT / path) for path in config.get("pytest", "testpaths").split()]
    options = ["--collect-only", "-p", "no:cacheprovider", "-p", "no:terminal"]
    return [*options, "-c", str(ini), "--rootdir", str(_REPO_ROOT), *paths]


def collect_all_capabilities(strict: bool = False) -> List[CapabilityItem]:
    """Collects all pytest and playwright tests and transforms them into CapabilityItems.

    strict=True (used by --check and before the catalog is written) raises CollectionError instead of silently
    returning a partial inventory when pytest or Playwright collection fails.
    """
    import pytest

    class Collector:
        def __init__(self):
            self.collected = []

        def pytest_collection_modifyitems(self, items):
            for item in items:
                self.collected.append(item.nodeid)

    col = Collector()
    exit_code = pytest.main(_pytest_collect_args(), plugins=[col])
    if strict and (exit_code != 0 or not col.collected):
        raise CollectionError(f"pytest collection failed (exit code {int(exit_code)})")

    items: List[CapabilityItem] = []
    seen_ids = set(_LEGACY_DOC_LINK_IDS.values())
    seen_doc_ids = set()

    for nodeid in col.collected:
        item = classify_pytest_test(nodeid)
        if _docs_link_id(nodeid) is not None:
            if item.id in seen_doc_ids:
                raise CollectionError(f"Duplicate stable documentation capability ID: {item.id}")
            seen_doc_ids.add(item.id)
            seen_ids.add(item.id)
            items.append(item)
            continue
        # Ensure unique ID
        counter = 1
        orig_id = item.id
        while item.id in seen_ids:
            item.id = f"{orig_id}_{counter}"
            counter += 1
        seen_ids.add(item.id)
        items.append(item)

    # Collect Playwright tests
    try:
        pw_cmd = "npx playwright test --list" if sys.platform == "win32" else ["npx", "playwright", "test", "--list"]
        pw_out = subprocess.check_output(
            pw_cmd, text=True, shell=(sys.platform == "win32"), encoding="utf-8", cwd=str(_REPO_ROOT)
        )
        for line in pw_out.splitlines():
            if "[chromium]" in line:
                pw_item = classify_playwright_test(line.strip())
                if pw_item:
                    counter = 1
                    orig_id = pw_item.id
                    while pw_item.id in seen_ids:
                        pw_item.id = f"{orig_id}_{counter}"
                        counter += 1
                    seen_ids.add(pw_item.id)
                    items.append(pw_item)
    except Exception as e:
        if strict:
            raise CollectionError(f"Playwright collection failed: {e}") from e
        print(f"Warning: Failed to collect Playwright tests: {e}", file=sys.stderr)

    if strict and not any(i.layer == "UI_E2E" for i in items):
        raise CollectionError("Playwright collection returned no tests (run `npm ci` first)")
    return items


def count_distinct_tests(items: List[CapabilityItem]) -> int:
    """Distinct tests: the parameter sets of one pytest test count once; a browser test is one test."""
    return len(
        {i.source_test if i.layer == "UI_E2E" else i.source_test.partition("[")[0] for i in items},
    )


def _counts_line(items: List[CapabilityItem]) -> str:
    return (
        f"Catalog entries: {len(items)}. Distinct tests (pytest parameters collapsed): {count_distinct_tests(items)}."
    )


def _pytest_key(module: str, name: str) -> str:
    """Key shared by pytest node IDs and JUnit records: module.Class.test[params]."""
    head, bracket, params = name.partition("[")
    return f"{module}.{head.replace('::', '.')}{bracket}{params}"


def capability_evidence_key(source_test: str) -> Tuple[str, ...]:
    """Evidence lookup key for a catalog source_test."""
    ui = re.match(r"^tests/ui/(?:.*/)?([^/:]+):(\d+):\d+ - (.*)$", source_test)
    if ui:
        return ("playwright", ui.group(1), ui.group(2), ui.group(3))
    path, _, name = source_test.replace("\\", "/").partition("::")
    module = path.removesuffix(".py").replace("/", ".")
    return ("pytest", _pytest_key(module, name))


def evidence_record_key(test_id: str) -> Optional[Tuple[str, ...]]:
    """Evidence lookup key for a CI snapshot record (see ci_evidence_snapshot.py)."""
    if test_id.startswith("pytest::"):
        classname, _, name = test_id[len("pytest::") :].partition("::")
        return ("pytest", _pytest_key(classname, name))
    pw = re.match(r"^playwright::([^:]+):(\d+)::(.*)$", test_id)
    if pw:
        return ("playwright", pw.group(1), pw.group(2), pw.group(3))
    return None


def load_committed_evidence(repo_root: Path = _REPO_ROOT) -> Tuple[Dict[str, Any], Dict[Tuple[str, ...], str]]:
    """Return (run metadata, {evidence key: record status}) from the committed CI snapshot."""
    from ci_evidence_snapshot import load_previous_labels

    manifest_path = repo_root / ".qa" / "evidence" / "latest_evidence.json"
    if not manifest_path.is_file():
        return {}, {}
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    records = load_previous_labels(manifest_path, repo_root)
    index: Dict[Tuple[str, ...], str] = {}
    for test_id, record in records.items():
        key = evidence_record_key(test_id)
        if key is not None:
            index[key] = str(record.get("status", "")).upper()
    meta = {"evidence_run_id": manifest.get("run_id"), "commit_sha": manifest.get("commit_sha")}
    return meta, index


def evidence_status(source_test: str, index: Dict[Tuple[str, ...], str]) -> str:
    """VERIFIED / FAILED / SKIPPED from the committed CI evidence, else UNVERIFIED."""
    key = capability_evidence_key(source_test)
    raw = index.get(key)
    if raw is None and key[0] == "playwright":
        # Line numbers move when a spec is edited, and with nested describe blocks
        # the catalog keeps the inner suite name where CI keeps the test title.
        # Accept file + title, then file + line, only when exactly one CI record matches.
        for same in ((lambda k: k[1] == key[1] and k[3] == key[3]), (lambda k: k[:3] == key[:3])):
            matches = [v for k, v in index.items() if k[0] == "playwright" and same(k)]
            if len(matches) == 1:
                raw = matches[0]
                break
    return _EVIDENCE_STATUS.get(raw or "", UNVERIFIED)


def apply_evidence_status(items: List[CapabilityItem], index: Dict[Tuple[str, ...], str]) -> None:
    for item in items:
        item.current_status = evidence_status(item.source_test, index)


def build_catalogs(capabilities: List[CapabilityItem], evidence_meta: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    """Return {file name: JSON document}: master_catalog.json only.

    No per-domain files are written: each was an exact copy of the master entries with
    that `domain`, so a per-domain view is the master capabilities filtered by `domain`.
    """
    by_domain: Dict[str, List[CapabilityItem]] = {d: [] for d in _DOMAINS}
    for item in capabilities:
        by_domain[item.domain if item.domain in by_domain else "platform"].append(item)

    summary: Dict[str, Any] = {
        "total_capabilities": len(capabilities),
        "by_domain": {d: len(items) for d, items in by_domain.items()},
        "by_layer": {},
        "by_priority": {},
        "by_status": {},
        "status_source": {
            **evidence_meta,
            "rule": "current_status is computed from the committed CI snapshot in .qa/evidence; "
            "UNVERIFIED means that snapshot has no record of the test.",
        },
    }
    for item in capabilities:
        summary["by_layer"][item.layer] = summary["by_layer"].get(item.layer, 0) + 1
        summary["by_priority"][item.priority] = summary["by_priority"].get(item.priority, 0) + 1
        summary["by_status"][item.current_status] = summary["by_status"].get(item.current_status, 0) + 1

    return {
        "master_catalog.json": {
            "version": "1.0.0",
            "summary": summary,
            "capabilities": [asdict(i) for i in capabilities],
        }
    }


def _without_status(doc: Dict[str, Any]) -> Dict[str, Any]:
    stripped = {k: v for k, v in doc.items() if k not in ("capabilities", "summary")}
    if "summary" in doc:
        stripped["summary"] = {k: v for k, v in doc["summary"].items() if k not in _STATUS_KEYS}
    stripped["capabilities"] = [
        {k: v for k, v in cap.items() if k != "current_status"} for cap in doc.get("capabilities", [])
    ]
    return stripped


def check_catalogs(
    expected: Dict[str, Dict[str, Any]], catalog_dir: Path, index: Dict[Tuple[str, ...], str]
) -> Tuple[List[str], List[str]]:
    """Compare the committed catalog with a fresh build. Returns (problems, notes)."""
    problems: List[str] = []
    notes: List[str] = []
    for name, doc in expected.items():
        path = catalog_dir / name
        if not path.is_file():
            problems.append(f"{name}: missing")
            continue
        try:
            committed = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            problems.append(f"{name}: not valid JSON ({exc})")
            continue
        if _without_status(committed) != _without_status(doc):
            old_ids = [c.get("id") for c in committed.get("capabilities", [])]
            new_ids = [c.get("id") for c in doc["capabilities"]]
            added = sorted(set(new_ids) - set(old_ids))
            removed = sorted(set(old_ids) - set(new_ids))
            detail = f"{len(old_ids)} committed vs {len(new_ids)} collected"
            if added:
                detail += f"; not in catalog: {', '.join(added[:5])}{' ...' if len(added) > 5 else ''}"
            if removed:
                detail += f"; no longer collected: {', '.join(removed[:5])}{' ...' if len(removed) > 5 else ''}"
            if not added and not removed:
                detail += "; entries or summary differ"
            problems.append(f"{name}: test inventory out of date ({detail})")
        understated = 0
        for cap in committed.get("capabilities", []):
            claimed = cap.get("current_status")
            actual = evidence_status(str(cap.get("source_test", "")), index)
            if claimed == actual:
                continue
            if claimed == UNVERIFIED:
                understated += 1
            else:
                problems.append(f"{name}: {cap.get('id')} claims {claimed} but committed CI evidence says {actual}")
        if understated and name == "master_catalog.json":
            notes.append(f"{understated} entries are UNVERIFIED but now have CI evidence; regenerate to refresh them")
    return problems, notes


def generate_and_save_catalogs(output_dir: Optional[Path] = None) -> Dict[str, Any]:
    """Generates tests/catalog/master_catalog.json (the only catalog file).

    Raises CollectionError, and writes nothing, when the collection is incomplete.
    """
    out = output_dir or (_REPO_ROOT / "tests" / "catalog")
    capabilities = collect_all_capabilities(strict=True)
    out.mkdir(parents=True, exist_ok=True)
    meta, index = load_committed_evidence()
    apply_evidence_status(capabilities, index)
    docs = build_catalogs(capabilities, meta)
    counts_line = _counts_line(capabilities)
    for name, doc in docs.items():
        with open(out / name, "w", encoding="utf-8") as f:
            capabilities = doc["capabilities"]
            if not capabilities:
                json.dump(doc, f, indent=2)
                continue
            # Keep summary readable and capability diffs at one line per entry.
            header = {key: value for key, value in doc.items() if key != "capabilities"}
            f.write(json.dumps(header, indent=2)[:-2])
            f.write(',\n  "capabilities": [\n')
            for idx, cap in enumerate(capabilities):
                if idx:
                    f.write(",\n")
                f.write("    ")
                json.dump(cap, f, separators=(",", ":"))
            f.write("\n  ]\n}")

    summary = docs["master_catalog.json"]["summary"]
    print(f"Master Capability Inventory generated successfully at {out}")
    print(counts_line)
    print(f"Total automated capabilities: {summary['total_capabilities']} (status: {summary['by_status']})")
    for d, count in summary["by_domain"].items():
        print(f"  - {d}: {count}")

    return docs["master_catalog.json"]


def run_check(catalog_dir: Optional[Path] = None) -> int:
    """Exit code 0 when the committed catalog matches the tests and the evidence, else 1."""
    out = catalog_dir or (_REPO_ROOT / "tests" / "catalog")
    try:
        capabilities = collect_all_capabilities(strict=True)
    except CollectionError as exc:
        print(f"Catalog check FAILED: {exc}", file=sys.stderr)
        return 1
    meta, index = load_committed_evidence()
    apply_evidence_status(capabilities, index)
    print(_counts_line(capabilities))
    problems, notes = check_catalogs(build_catalogs(capabilities, meta), out, index)
    for note in notes:
        print(f"Note: {note}")
    if problems:
        print("Catalog check FAILED: tests/catalog is out of date.", file=sys.stderr)
        for problem in problems:
            print(f"  - {problem}", file=sys.stderr)
        print(
            "Fix: run `python qa-engine/catalog_manager.py` (after `npm ci`) and commit tests/catalog.", file=sys.stderr
        )
        return 1
    print(f"Catalog check passed: {len(capabilities)} capabilities match the collected tests and CI evidence.")
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Generate or check the master capability catalog.")
    parser.add_argument("--check", action="store_true", help="do not write; exit 1 if tests/catalog is out of date")
    args = parser.parse_args(argv)
    if args.check:
        return run_check()
    try:
        generate_and_save_catalogs()
    except CollectionError as exc:
        print(f"Catalog not changed: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
