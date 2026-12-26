"""Catalog text says that it is generated, the CLI prints entries and distinct tests, and
an incomplete collection never replaces the catalog."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

import catalog_manager
import orchestrator
from catalog_manager import AUTO_TEXT_LABEL, classify_playwright_test, classify_pytest_test, count_distinct_tests


def test_pytest_entry_text_is_labelled_as_auto_generated():
    item = classify_pytest_test("tests/unit/test_x.py::test_seat_is_released[a-b]")
    assert AUTO_TEXT_LABEL == "Auto-generated from the test name"
    assert item.description == f"{AUTO_TEXT_LABEL}: Seat Is Released (PLATFORM domain, UNIT layer)."
    assert item.expected_result == f"{AUTO_TEXT_LABEL}: the test for Seat Is Released passes."


def test_playwright_entry_text_is_labelled_as_auto_generated():
    item = classify_playwright_test("[chromium] › a.spec.ts:1:1 › Suite › Scenario")
    assert item.description == f"{AUTO_TEXT_LABEL}: Playwright browser test for Scenario."
    assert item.expected_result == f"{AUTO_TEXT_LABEL}: the browser test for Scenario passes."


def _items():
    ui = classify_playwright_test("[chromium] › a.spec.ts:1:1 › Suite › Scenario [mobile]")
    return [
        classify_pytest_test("tests/unit/test_x.py::test_a[1]"),
        classify_pytest_test("tests/unit/test_x.py::test_a[2::x[y]]"),
        classify_pytest_test("tests/unit/test_x.py::TestB::test_a[1]"),
        classify_pytest_test("tests/unit/test_y.py::test_a"),
        ui,
        classify_playwright_test("[chromium] › a.spec.ts:1:1 › Suite › Scenario [desktop]"),
    ]


def test_distinct_tests_collapse_pytest_parameters_only():
    assert count_distinct_tests(_items()) == 5


def test_check_prints_entries_and_distinct_tests(monkeypatch, capsys):
    monkeypatch.setattr(catalog_manager, "collect_all_capabilities", lambda strict=False: _items())
    monkeypatch.setattr(catalog_manager, "check_catalogs", lambda *args: ([], []))
    assert catalog_manager.main(["--check"]) == 0
    assert "Catalog entries: 6. Distinct tests (pytest parameters collapsed): 5." in capsys.readouterr().out


def test_generate_prints_both_numbers_and_keeps_the_summary_keys(monkeypatch, capsys, tmp_path):
    monkeypatch.setattr(catalog_manager, "collect_all_capabilities", lambda strict=False: _items())
    catalog = catalog_manager.generate_and_save_catalogs(tmp_path)
    assert "Catalog entries: 6. Distinct tests (pytest parameters collapsed): 5." in capsys.readouterr().out
    assert set(catalog["summary"]) == {
        "total_capabilities",
        "by_domain",
        "by_layer",
        "by_priority",
        "by_status",
        "status_source",
    }


QA_ENGINE = Path(catalog_manager.__file__).resolve().parent

_COLLECT_FROM_ELSEWHERE = """
import json, sys
from pathlib import Path
import catalog_manager
catalog_manager._REPO_ROOT = Path(sys.argv[1])
catalog_manager.subprocess.check_output = lambda *args, **kwargs: ""
print(json.dumps([item.source_test for item in catalog_manager.collect_all_capabilities()]))
"""


@pytest.mark.parametrize("folder", [".", "backend", "tests/unit", "/"])
def test_collection_does_not_depend_on_the_current_folder(tmp_path, folder):
    root = tmp_path / "repo"
    for name in ("backend/tests/test_b.py", "tests/unit/test_a.py"):
        (root / name).parent.mkdir(parents=True)
        (root / name).write_text("def test_one():\n    pass\n", encoding="utf-8")
    (root / "pytest.ini").write_text("[pytest]\ntestpaths = backend/tests tests\n", encoding="utf-8")

    done = subprocess.run(
        [sys.executable, "-c", _COLLECT_FROM_ELSEWHERE, str(root)],
        cwd=root / folder,
        env={**os.environ, "PYTHONPATH": str(QA_ENGINE)},
        capture_output=True,
        text=True,
        timeout=60,
    )

    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout.splitlines()[-1]) == [
        "backend/tests/test_b.py::test_one",
        "tests/unit/test_a.py::test_one",
    ]


@pytest.fixture
def incomplete_collection(monkeypatch, tmp_path):
    """A repository with a committed catalog of 6 entries where Playwright cannot be listed."""
    catalog = tmp_path / "tests" / "catalog" / "master_catalog.json"
    monkeypatch.setattr(catalog_manager, "_REPO_ROOT", tmp_path)
    monkeypatch.setattr(orchestrator, "_REPO_ROOT", tmp_path)
    monkeypatch.setattr(catalog_manager, "collect_all_capabilities", lambda strict=False: _items())
    catalog_manager.generate_and_save_catalogs()

    def collect(strict=False):
        if strict:
            raise catalog_manager.CollectionError("Playwright collection returned no tests")
        return _items()[:1]

    monkeypatch.setattr(catalog_manager, "collect_all_capabilities", collect)
    return catalog


def test_incomplete_collection_keeps_the_catalog_and_fails(incomplete_collection, capsys):
    before = incomplete_collection.read_bytes()

    assert catalog_manager.main([]) == 1

    assert incomplete_collection.read_bytes() == before
    error = capsys.readouterr().err
    assert "Playwright collection returned no tests" in error
    assert "not changed" in error


def test_pipeline_step_reports_an_incomplete_collection(incomplete_collection):
    before = incomplete_collection.read_bytes()

    step = orchestrator.DiscoveryAgent().run()

    assert step["status"] == "FAILED"
    assert "Playwright collection returned no tests" in step["error"]
    assert step["total_capabilities"] == 6, "the count of the unchanged catalog"
    assert incomplete_collection.read_bytes() == before


def test_pipeline_step_without_any_catalog_counts_nothing(incomplete_collection):
    incomplete_collection.unlink()
    step = orchestrator.DiscoveryAgent().run()
    assert (step["status"], step["total_capabilities"]) == ("FAILED", 0)
