"""One evidence pipeline (roadmap P2-2).

* Every committed CI snapshot in .qa/evidence opens in the Run/Test Explorer.
* Only CI writes .qa/evidence; local runs go to the git-ignored .qa/local-evidence.
* The capability catalog's status comes from committed CI evidence, never a
  hard-coded VERIFIED, and ``catalog_manager --check`` catches a stale catalog.
"""

import base64
import gzip
import json
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

import catalog_manager
import evidence_engine
from app.core import evidence_explorer
from catalog_manager import CapabilityItem

REPO_ROOT = Path(__file__).resolve().parents[2]
EVIDENCE_DIR = REPO_ROOT / ".qa" / "evidence"
CATALOG_DIR = REPO_ROOT / "tests" / "catalog"
SNAPSHOTS = sorted(EVIDENCE_DIR.glob("RUN-*.json.gz.b64"))


def _decode(path: Path) -> dict:
    return json.loads(gzip.decompress(base64.b64decode(path.read_text(encoding="utf-8"))))


# --- 1. Every committed snapshot opens -------------------------------------------------


def test_repository_has_committed_ci_snapshots():
    assert len(SNAPSHOTS) >= 3


@pytest.mark.parametrize("snapshot", SNAPSHOTS, ids=lambda p: p.name)
def test_every_committed_snapshot_opens_in_the_run_explorer(snapshot):
    expected = _decode(snapshot)
    run_id = expected["run_id"]

    detail = evidence_explorer.get_run_detail(run_id)
    assert detail is not None, f"{snapshot.name} cannot be opened"
    assert detail["run_id"] == run_id
    assert detail["total_tests"] == expected["total_tests"] == len(expected["records"])
    assert detail["passed_tests"] == expected["passed_tests"]
    assert detail["commit_sha"] == expected["commit_sha"]

    actual_run_id, records = evidence_explorer.get_run_records(run_id)
    assert actual_run_id == run_id
    assert [r["test_id"] for r in records] == [r["test_id"] for r in expected["records"]]

    page = evidence_explorer.get_paginated_tests(run_id=run_id, limit=5)
    assert page["run_id"] == run_id and page["total"] == expected["total_tests"]


def test_run_history_lists_every_committed_snapshot_once():
    run_ids = [run["run_id"] for run in evidence_explorer.get_all_runs()]
    assert sorted(run_ids) == sorted(_decode(p)["run_id"] for p in SNAPSHOTS)


def test_run_summary_counts_capabilities_from_the_catalog():
    run = evidence_explorer.get_all_runs()[0]
    catalog = json.loads((CATALOG_DIR / "master_catalog.json").read_text(encoding="utf-8"))
    assert run["total_capabilities"] == len(catalog["capabilities"])


def _store_run(monkeypatch, tmp_path, data: dict, name: str = "latest_evidence.json") -> None:
    evidence_dir = tmp_path / ".qa" / "evidence"
    evidence_dir.mkdir(parents=True, exist_ok=True)
    (evidence_dir / name).write_text(json.dumps(data), encoding="utf-8")
    monkeypatch.setattr(evidence_explorer, "_REPO_ROOT", tmp_path)


def test_run_without_metadata_shows_no_default_values(monkeypatch, tmp_path):
    _store_run(monkeypatch, tmp_path, {"run_id": "RUN-A", "records": []})
    run = evidence_explorer.get_run_detail("RUN-A")
    assert run["environment"] is run["commit_sha"] is None
    for field in ("timestamp", "start_time", "end_time", "duration_formatted", "branch"):
        assert run[field] == "", field
    assert run["duration_sec"] == run["duration_seconds"] == run["pass_rate"] == 0
    assert run["status"] == run["overall_status"] == "FAIL"
    assert run["domains_executed"] == run["layers_executed"] == []


def test_failed_run_is_counted_from_its_records(monkeypatch, tmp_path):
    statuses = ["PASS", "FAIL", "SKIPPED", "BLOCKED", None]
    records = [
        {"test_id": f"pytest::tests.a::test_{i}", "domain": "airline", "layer": "API", "status": status}
        for i, status in enumerate(statuses)
    ]
    _store_run(monkeypatch, tmp_path, {"run_id": "RUN-A", "records": records})
    run = evidence_explorer.get_run_detail("RUN-A")
    assert (run["status"], run["pass_rate"], run["quality_gate"]["status"]) == ("FAIL", 20.0, "NOT_RECORDED")
    assert (run["total_tests"], run["passed"], run["failed"], run["skipped"], run["blocked"]) == (5, 1, 1, 1, 1)
    assert run["domains_executed"] == ["airline"] and run["domains"]["airline"] == {
        "total": 5,
        "passed": 1,
        "failed": 1,
    }

    page = evidence_explorer.get_paginated_tests(run_id="RUN-A")
    assert (page["total"], page["passed"], page["failed"], page["skipped"], page["blocked"]) == (5, 1, 1, 1, 1)
    assert [t["status"] for t in page["tests"]] == ["PASS", "FAIL", "SKIPPED", "BLOCKED", "UNKNOWN"]
    assert {(t["priority"], t["timestamp"], t["duration_sec"]) for t in page["tests"]} == {(None, None, 0)}


def test_unknown_run_never_returns_another_run(monkeypatch, tmp_path):
    _store_run(monkeypatch, tmp_path, {"run_id": "RUN-A", "records": [{"test_id": "t", "status": "PASS"}]})
    # A file whose stored run id differs from its name is found by the stored id only.
    _store_run(monkeypatch, tmp_path, {"run_id": "RUN-B", "records": []}, name="RUN-C.json")
    for unknown in ("RUN-C", "RUN-X", "../RUN-A"):
        assert evidence_explorer.get_run_records(unknown) == ("NONE", [])
        assert evidence_explorer.get_run_detail(unknown) is None
        assert evidence_explorer.get_paginated_tests(run_id=unknown) is None
    assert evidence_explorer.get_run_records("RUN-B") == ("RUN-B", [])
    for latest in (None, "latest", "LATEST"):
        assert evidence_explorer.get_paginated_tests(run_id=latest)["run_id"] == "RUN-A"


def test_catalog_index_is_built_once_for_a_whole_run(monkeypatch):
    # The Test Explorer links every record to the catalog. With a loop over the catalog
    # per record this needed millions of key comparisons; an index needs one key per entry.
    calls = 0
    real_key = evidence_explorer._test_key

    def counted(test_id):
        nonlocal calls
        calls += 1
        return real_key(test_id)

    monkeypatch.setattr(evidence_explorer, "_CATALOG_INDEX", None)
    monkeypatch.setattr(evidence_explorer, "_test_key", counted)
    total = evidence_explorer.get_paginated_tests()["total"]
    assert total > 0
    assert calls <= total + len(evidence_explorer.get_master_catalog()["capabilities"])


def test_snapshot_lookup_still_rejects_path_traversal(tmp_path):
    (tmp_path / "RUN-A.json.gz.b64").write_text("", encoding="utf-8")
    assert evidence_explorer._find_run_file(tmp_path, "RUN-A").name == "RUN-A.json.gz.b64"
    for bad in ("../RUN-A", "RUN-A.json", "", "RUN A"):
        assert evidence_explorer._find_run_file(tmp_path, bad) is None


def test_corrupt_snapshot_is_ignored(tmp_path):
    bad = tmp_path / "RUN-BAD.json.gz.b64"
    bad.write_text("not base64!", encoding="utf-8")
    assert evidence_explorer._load_evidence_file(bad) is None


# --- 2. CI is the only writer of committed evidence ------------------------------------


def test_local_runs_write_to_an_ignored_folder_not_committed_evidence():
    assert evidence_engine._EVIDENCE_DIR == REPO_ROOT / ".qa" / "local-evidence"
    assert evidence_engine.COMMITTED_EVIDENCE_DIR == EVIDENCE_DIR
    ignored = subprocess.run(
        ["git", "check-ignore", "-q", ".qa/local-evidence/latest_evidence.json"],
        cwd=REPO_ROOT,
    )
    assert ignored.returncode == 0, ".qa/local-evidence must be git-ignored"
    assert evidence_engine.EvidenceEngine().evidence_dir == evidence_engine._EVIDENCE_DIR


def test_local_engine_refuses_to_overwrite_committed_evidence(monkeypatch, tmp_path):
    # A copy of the committed folder stands in for it, so a regression cannot
    # overwrite the real tracked evidence while this test runs.
    committed = tmp_path / "evidence"
    committed.mkdir()
    latest = committed / "latest_evidence.json"
    latest.write_bytes((EVIDENCE_DIR / "latest_evidence.json").read_bytes())
    monkeypatch.setattr(evidence_engine, "COMMITTED_EVIDENCE_DIR", committed)
    monkeypatch.setattr(evidence_engine, "_REPO_ROOT", tmp_path)
    monkeypatch.setattr(evidence_engine, "get_current_git_sha", lambda: "d" * 40)
    before = latest.read_bytes()
    with pytest.raises(ValueError, match="written only by CI"):
        evidence_engine.EvidenceEngine(committed).save_run_summary([], run_id="RUN-LOCAL")
    assert latest.read_bytes() == before
    assert not (committed / "RUN-LOCAL.json").exists()


def test_local_run_lands_in_the_local_folder(monkeypatch, tmp_path):
    local = tmp_path / "local-evidence"
    monkeypatch.setattr(evidence_engine, "_EVIDENCE_DIR", local)
    monkeypatch.setattr(evidence_engine, "get_current_git_sha", lambda: "d" * 40)
    summary = evidence_engine.EvidenceEngine().save_run_summary([], run_id="RUN-LOCAL")
    assert summary.run_id == "RUN-LOCAL"
    assert (local / "latest_evidence.json").is_file() and (local / "RUN-LOCAL.json").is_file()


# --- 3. Catalog status is computed from evidence and checked ---------------------------


def _item(source_test: str, status: str = catalog_manager.UNVERIFIED) -> CapabilityItem:
    return CapabilityItem(
        id=f"CAP-{source_test}",
        domain="platform",
        feature="f",
        layer="UNIT",
        priority="HIGH",
        test_type="FUNCTIONAL",
        description="d",
        preconditions="p",
        expected_result="e",
        automation_status="AUTOMATED",
        production_safe=True,
        evidence_requirement="r",
        source_test=source_test,
        current_status=status,
    )


INDEX = {
    catalog_manager.evidence_record_key(test_id): status
    for test_id, status in {
        "pytest::backend.tests.test_airlines::test_list_airlines": "PASS",
        "pytest::tests.unit.test_x.TestA::test_b[GET /bookings-admin]": "PASS",
        "pytest::tests.unit.test_x::test_fails": "FAIL",
        "playwright::a.spec.ts:12::TEST A — journey": "PASS",
        "playwright::b.spec.ts:40::Moved title": "PASS",
    }.items()
}


@pytest.mark.parametrize(
    "source_test, expected",
    [
        ("backend/tests/test_airlines.py::test_list_airlines", "VERIFIED"),
        ("tests/unit/test_x.py::TestA::test_b[GET /bookings-admin]", "VERIFIED"),
        ("tests/unit/test_x.py::test_fails", "FAILED"),
        ("tests/unit/test_x.py::test_never_run_in_ci", "UNVERIFIED"),
        ("tests/ui/a.spec.ts:12:7 - TEST A — journey", "VERIFIED"),
        ("tests/ui/visual/b.spec.ts:55:3 - Moved title", "VERIFIED"),
        ("tests/ui/a.spec.ts:99:3 - Unknown", "UNVERIFIED"),
    ],
)
def test_status_comes_from_ci_evidence(source_test, expected):
    assert catalog_manager.evidence_status(source_test, INDEX) == expected


def test_classifiers_never_hard_code_verified():
    item = catalog_manager.classify_pytest_test("tests/unit/test_x.py::test_y")
    ui = catalog_manager.classify_playwright_test("[chromium] › a.spec.ts:1:1 › Suite › Scenario")
    assert item.current_status == ui.current_status == "UNVERIFIED"


def test_committed_catalog_claims_only_what_committed_evidence_shows():
    _, index = catalog_manager.load_committed_evidence(REPO_ROOT)
    catalog = json.loads((CATALOG_DIR / "master_catalog.json").read_text(encoding="utf-8"))
    claims = [
        (c["current_status"], catalog_manager.evidence_status(c["source_test"], index)) for c in catalog["capabilities"]
    ]
    assert all(claimed in (actual, "UNVERIFIED") for claimed, actual in claims)
    counts = {}
    for claimed, _ in claims:
        counts[claimed] = counts.get(claimed, 0) + 1
    assert catalog["summary"]["by_status"] == counts
    assert (
        catalog["summary"]["status_source"]["evidence_run_id"]
        == json.loads((EVIDENCE_DIR / "latest_evidence.json").read_text(encoding="utf-8"))["run_id"]
    )
    assert counts.get("VERIFIED", 0) > 0


def _write(directory: Path, docs: dict) -> None:
    directory.mkdir(exist_ok=True)
    for name, doc in docs.items():
        (directory / name).write_text(json.dumps(doc), encoding="utf-8")


def _build(items):
    catalog_manager.apply_evidence_status(items, INDEX)
    return catalog_manager.build_catalogs(items, {"evidence_run_id": "RUN-CI-1"})


def test_build_writes_only_the_master_catalog_with_domain_views_derivable():
    items = [_item("tests/unit/test_x.py::test_fails"), _item("tests/unit/test_x.py::test_new")]
    items[0].domain = "airline"
    docs = _build(items)
    assert list(docs) == ["master_catalog.json"]
    master = docs["master_catalog.json"]
    assert master["summary"]["by_domain"]["airline"] == 1
    assert master["summary"]["by_domain"]["platform"] == 1
    for domain, count in master["summary"]["by_domain"].items():
        view = [c for c in master["capabilities"] if c["domain"] == domain]
        assert len(view) == count


def test_committed_catalog_has_no_per_domain_copies():
    for domain in catalog_manager._DOMAINS:
        assert not (CATALOG_DIR / f"{domain}.json").exists(), f"{domain}.json is no longer generated"
    master = json.loads((CATALOG_DIR / "master_catalog.json").read_text(encoding="utf-8"))
    by_domain = master["summary"]["by_domain"]
    assert sum(by_domain.values()) == len(master["capabilities"])
    for domain, count in by_domain.items():
        assert sum(1 for c in master["capabilities"] if c["domain"] == domain) == count


def test_check_passes_for_an_up_to_date_catalog(tmp_path):
    docs = _build([_item("tests/unit/test_x.py::test_fails"), _item("tests/unit/test_x.py::test_new")])
    _write(tmp_path, docs)
    assert catalog_manager.check_catalogs(docs, tmp_path, INDEX) == ([], [])


def test_check_fails_when_a_test_is_missing_from_the_catalog(tmp_path):
    _write(tmp_path, _build([_item("tests/unit/test_x.py::test_fails")]))
    fresh = _build([_item("tests/unit/test_x.py::test_fails"), _item("tests/unit/test_x.py::test_new")])
    problems, _ = catalog_manager.check_catalogs(fresh, tmp_path, INDEX)
    assert any("inventory out of date" in p for p in problems)


def test_check_fails_on_a_hard_coded_verified_claim(tmp_path):
    docs = _build([_item("tests/unit/test_x.py::test_never_run_in_ci")])
    stale = json.loads(json.dumps(docs))
    stale["master_catalog.json"]["capabilities"][0]["current_status"] = "VERIFIED"
    _write(tmp_path, stale)
    problems, _ = catalog_manager.check_catalogs(docs, tmp_path, INDEX)
    assert problems == [
        f"master_catalog.json: {docs['master_catalog.json']['capabilities'][0]['id']} "
        "claims VERIFIED but committed CI evidence says UNVERIFIED"
    ]


def test_check_allows_unverified_entries_that_ci_has_since_recorded(tmp_path):
    docs = _build([_item("backend/tests/test_airlines.py::test_list_airlines")])
    older = json.loads(json.dumps(docs))
    for doc in older.values():
        for cap in doc["capabilities"]:
            cap["current_status"] = "UNVERIFIED"
    _write(tmp_path, older)
    problems, notes = catalog_manager.check_catalogs(docs, tmp_path, INDEX)
    assert problems == [] and len(notes) == 1


def test_check_mode_fails_closed_when_collection_fails(monkeypatch, capsys):
    def broken(strict=False):
        assert strict is True
        raise catalog_manager.CollectionError("Playwright collection failed: npx not found")

    monkeypatch.setattr(catalog_manager, "collect_all_capabilities", broken)
    assert catalog_manager.main(["--check"]) == 1
    assert "npx not found" in capsys.readouterr().err


def test_docs_link_ids_do_not_depend_on_collection_order(monkeypatch):
    node_prefix = "tests/unit/test_docs_links.py::test_relative_links_resolve["
    old_first = node_prefix + "AGENTS.md]"
    old_middle = node_prefix + "docs/NIGHTLY_CHECKS.md]"
    old_last = node_prefix + "docs/security/OWASP_LLM_TOP10.md]"
    new_one = node_prefix + "docs/MULTI_AGENT_RULES.md]"
    new_two = node_prefix + "docs/A_NEW_PAGE.md]"
    unrelated = "tests/unit/test_example.py::test_relative_links_resolve[AGENTS.md]"

    def collect(nodes):
        def fake_pytest_main(args, plugins):
            items = [SimpleNamespace(nodeid=node) for node in nodes]
            plugins[0].pytest_collection_modifyitems(items)
            return 0

        monkeypatch.setattr(pytest, "main", fake_pytest_main)
        monkeypatch.setattr(catalog_manager.subprocess, "check_output", lambda *args, **kwargs: "")
        return {item.source_test: item.id for item in catalog_manager.collect_all_capabilities()}

    initial = collect([old_first, old_middle, old_last])
    updated = collect([unrelated, new_two, old_last, new_one, old_middle, old_first])
    assert initial == {
        old_first: "CAP-PLT-TEST_RELATIVE_LINKS_RESOLVE_",
        old_middle: "CAP-PLT-TEST_RELATIVE_LINKS_RESOLVE__28",
        old_last: "CAP-PLT-TEST_RELATIVE_LINKS_RESOLVE__50",
    }
    assert {node: updated[node] for node in initial} == initial
    assert len(set(updated.values())) == len(updated)
    assert updated[new_one] == "CAP-PLT-DOC-LINK-V2-20E637A6FA523A1B1DD2E0850624A675"
    assert updated[new_two] == collect([new_two])[new_two]
    assert collect([old_middle])[old_middle] == initial[old_middle]
    with pytest.raises(catalog_manager.CollectionError, match="Duplicate stable documentation capability ID"):
        collect([old_first, old_first])
