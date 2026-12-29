"""Exact-candidate provenance and negative controls: no network."""

import copy
import importlib.util
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location("candidate_check_gate", ROOT / "scripts/check_sha_green.py")
gate = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = gate
SPEC.loader.exec_module(gate)

SHA = "a" * 40
REPO = "owner/repo"
NOW = datetime(2026, 12, 29, 12, tzinfo=timezone.utc)


def samples():
    runs, metadata = [], {}
    for i, (name, workflow) in enumerate(gate.CHECK_WORKFLOWS.items(), 1):
        source = 100 if workflow == "nightly-cross-browser.yml" else i
        runs.append(
            {
                "id": i,
                "name": name,
                "app": {"id": 15368, "slug": "github-actions"},
                "head_sha": SHA,
                "status": "completed",
                "conclusion": "success",
                "completed_at": NOW.isoformat(),
                "details_url": f"https://github.com/{REPO}/actions/runs/{source}/job/{i}",
            }
        )
        metadata[source] = {
            "path": ".github/workflows/" + workflow,
            "head_sha": SHA,
            "head_branch": "main",
            "repository": {"full_name": REPO},
        }
    return runs, metadata


def manifest(runs, metadata):
    return gate.candidate_manifest(runs, SHA, REPO, metadata.__getitem__, NOW)


def test_complete_evidence_has_exactly_all_eighteen_checks():
    runs, metadata = samples()
    result = manifest(runs, metadata)
    assert result["verdict"] == "GO"
    assert result["candidate_sha"] == SHA
    assert len(result["checks"]) == 18
    assert set(result["browser_projects"]) == {"firefox", "webkit", "mobile-chrome", "mobile-safari"}


@pytest.mark.parametrize(
    "field,value",
    [
        ("head_sha", "b" * 40),
        ("conclusion", "failure"),
        ("conclusion", "skipped"),
        ("status", "queued"),
        ("completed_at", (NOW - timedelta(hours=25)).isoformat()),
        ("details_url", "https://other.example/runs/1/job/1"),
        ("app", {"id": 1, "slug": "github-actions"}),
    ],
)
def test_wrong_or_stale_evidence_blocks(field, value):
    runs, metadata = samples()
    runs[-1][field] = value
    assert manifest(runs, metadata)["verdict"] == "NO_GO"


def test_missing_browser_blocks():
    runs, metadata = samples()
    assert manifest(runs[:-1], metadata)["verdict"] == "NO_GO"


def test_wrong_workflow_and_mixed_browser_runs_block():
    runs, metadata = samples()
    bad = copy.deepcopy(metadata)
    bad[100]["path"] = ".github/workflows/ci.yml"
    assert manifest(runs, bad)["verdict"] == "NO_GO"
    metadata[101] = metadata[100].copy()
    runs[-1]["details_url"] = f"https://github.com/{REPO}/actions/runs/101/job/{runs[-1]['id']}"
    assert manifest(runs, metadata)["verdict"] == "NO_GO"
