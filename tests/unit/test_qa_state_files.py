"""Tracked .qa/autonomous records point at files that exist, and unused state copies stay deleted (P3-8)."""

import json
from pathlib import Path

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
