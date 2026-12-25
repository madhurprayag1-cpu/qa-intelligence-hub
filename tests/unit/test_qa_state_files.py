"""Tracked .qa/autonomous records are labelled historical and point at files that exist, and unused state copies stay deleted (P3-8)."""

import json
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
AUTONOMOUS = REPO_ROOT / ".qa" / "autonomous"


def test_release_candidate_evidence_paths_exist():
    record = json.loads((AUTONOMOUS / "final-release-candidate.json").read_text(encoding="utf-8"))
    missing = [p for p in record["evidence"] if not (REPO_ROOT / p).exists()]
    assert missing == []


def test_unused_autonomous_state_copies_are_deleted():
    for name in ("project-state.json", "reconciliation-state.json", "reconciliation-analysis.json"):
        assert not (AUTONOMOUS / name).exists(), name
    assert not (REPO_ROOT / ".qa" / "autonomous-project-state.json").exists()
    assert not (REPO_ROOT / "backend" / "main.py").exists()


HISTORICAL_LABEL = "Historical. Not current evidence, not a certification."
HISTORICAL_FILES = [
    ".qa/autonomous/acceptance-report.json",
    ".qa/autonomous/acceptance-report.md",
    ".qa/autonomous/final-production-certification.json",
    ".qa/autonomous/final-production-certification.md",
    ".qa/autonomous/final-release-candidate.json",
    ".qa/autonomous/goals/GOAL-AUTO-001.json",
    ".qa/autonomous/pr_release_manifest.json",
    ".qa/autonomous/release-authorization.json",
    ".qa/autonomous/runs/RUN-FACTORY-20261007-070408.json",
    ".qa/autonomous/runs/RUN-FACTORY-20261007-070633.json",
    ".qa/autonomous/runs/RUN-FACTORY-20261007-070733.json",
    ".qa/autonomous/runs/RUN-FACTORY-20261007-071056.json",
    ".qa/autonomous/state.json",
    ".qa/goals/GOAL-AUTO-001.json",
    "reports/RELEASE_PR_PROMOTION.md",
]


def _tracked_text(name: str) -> str:
    """The version git tracks (its index), so a record staged for commit is checked too.

    A pipeline run rewrites some of these files in the working tree and then runs
    this suite. Its live records are current, so they carry no historical label.
    """
    return subprocess.run(
        ["git", "show", f":{name}"], cwd=REPO_ROOT, check=True, capture_output=True, encoding="utf-8"
    ).stdout


@pytest.mark.parametrize("name", HISTORICAL_FILES)
def test_old_run_records_are_labelled_and_claim_no_compliance(name):
    text = _tracked_text(name)
    if name.endswith(".json"):
        assert json.loads(text)["notice"].startswith(HISTORICAL_LABEL)
    else:
        assert text.splitlines()[2].startswith(f"> **{HISTORICAL_LABEL}**")
    for claim in ('"pci_dss": "100%"', "100% compliance", "PCI DSS Compliance", '"status": "SECURE"', "0.92"):
        assert claim not in text, claim
