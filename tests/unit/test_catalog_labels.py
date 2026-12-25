"""Catalog text says that it is generated, and the CLI prints entries and distinct tests."""

import catalog_manager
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
