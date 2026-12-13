"""Unit tests for qa-engine/regression_lane.py (CI regression fast lane + miss rate)."""
import json
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "qa-engine"))
import regression_lane as rl  # noqa: E402

REPO = Path(__file__).resolve().parents[2]


def test_payment_change_selects_mapped_existing_tests():
    plan = rl.build_plan(["backend/app/routers/payments.py"], repo=REPO)
    assert plan["full_suite"] is False
    assert "tests/api/test_payments.py" in plan["targets"]
    assert plan["dropped"] == []
    assert all((REPO / t).exists() for t in plan["targets"])


def test_changed_test_file_is_always_selected():
    plan = rl.build_plan(["tests/unit/test_flaky_tests.py"], repo=REPO)
    assert "tests/unit/test_flaky_tests.py" in plan["targets"]


@pytest.mark.parametrize("path", ["conftest.py", "tests/conftest.py", "pytest.ini", "backend/requirements.txt"])
def test_shared_config_change_selects_full_suite(path):
    plan = rl.build_plan(["frontend/src/App.tsx", path], repo=REPO)
    assert plan["full_suite"] is True
    assert plan["targets"] == ["backend/tests/", "tests/"]


def test_nonexistent_selection_is_dropped_and_reported(tmp_path):
    plan = rl.build_plan(["backend/app/routers/payments.py"], repo=tmp_path)
    assert plan["targets"] == []
    assert "tests/api/test_payments.py" in plan["dropped"]


def test_empty_diff_runs_nothing():
    plan = rl.build_plan([], repo=REPO)
    assert plan["targets"] == [] and plan["full_suite"] is False


JUNIT = """<?xml version="1.0"?><testsuites><testsuite name="pytest">
<testcase classname="tests.api.test_payments" name="test_ok"/>
<testcase classname="tests.api.test_payments.TestRefund" name="test_refund"><failure message="x"/></testcase>
<testcase classname="tests.unit.test_pricing" name="test_total"><error message="y"/></testcase>
</testsuite></testsuites>"""


@pytest.fixture
def junit(tmp_path):
    path = tmp_path / "pytest-report.xml"
    path.write_text(JUNIT, encoding="utf-8")
    return path


def test_classname_maps_to_test_file():
    assert rl._test_file_from_classname("tests.api.test_payments.TestRefund") == "tests/api/test_payments.py"
    assert rl._test_file_from_classname("tests.unit.test_x") == "tests/unit/test_x.py"


def test_miss_rate_counts_failures_outside_selection(junit):
    report = rl.miss_report({"targets": ["tests/api/test_payments.py"]}, rl.junit_failures(junit))
    assert report["full_suite_failures"] == 2
    assert report["missed_failures"] == 1
    assert report["miss_rate"] == 0.5
    assert report["missed_tests"] == ["tests.unit.test_pricing::test_total"]


def test_directory_target_selects_files_below_it(junit):
    report = rl.miss_report({"targets": ["tests/"], "full_suite": True}, rl.junit_failures(junit))
    assert report["miss_rate"] == 0.0


def test_full_suite_covers_both_pytest_roots(tmp_path):
    """pytest.ini testpaths are backend/tests and tests; a backend test failure is not a miss."""
    path = tmp_path / "b.xml"
    path.write_text('<testsuites><testsuite><testcase classname="backend.tests.test_health" name="t">'
                    '<failure message="x"/></testcase></testsuite></testsuites>')
    report = rl.miss_report({"targets": rl.FULL_SUITE, "full_suite": True}, rl.junit_failures(path))
    assert report["miss_rate"] == 0.0


def test_no_failures_reports_not_applicable(tmp_path):
    path = tmp_path / "ok.xml"
    path.write_text('<testsuites><testsuite><testcase classname="tests.a.test_b" name="t"/></testsuite></testsuites>')
    report = rl.miss_report({"targets": []}, rl.junit_failures(path))
    assert report["miss_rate"] is None
    assert "n/a" in rl.miss_markdown(report)


def test_select_without_base_falls_back_to_full_suite(tmp_path):
    plan_json, args_txt = tmp_path / "plan.json", tmp_path / "args.txt"
    assert rl.main(["select", "--base", rl.NULL_SHA, "--output-json", str(plan_json),
                    "--output-args", str(args_txt)]) == 0
    assert json.loads(plan_json.read_text())["full_suite"] is True
    assert args_txt.read_text().split() == ["backend/tests/", "tests/"]


def test_select_reads_a_real_git_diff(tmp_path):
    def git(*a):
        subprocess.run(["git", *a], cwd=tmp_path, check=True, capture_output=True)
    git("init", "-q")
    git("-c", "user.email=t@example.com", "-c", "user.name=t", "commit", "-q", "--allow-empty", "-m", "base")
    (tmp_path / "a.txt").write_text("x")
    git("add", "a.txt")
    git("-c", "user.email=t@example.com", "-c", "user.name=t", "commit", "-q", "-m", "head")
    assert rl.changed_files("HEAD~1", "HEAD", repo=tmp_path) == ["a.txt"]


def test_miss_rate_cli_writes_outputs(junit, tmp_path):
    plan = tmp_path / "plan.json"
    plan.write_text(json.dumps({"targets": ["tests/unit/"]}))
    md, js = tmp_path / "m.md", tmp_path / "m.json"
    assert rl.main(["miss-rate", "--plan", str(plan), "--full-junit-xml", str(junit),
                    "--output-markdown", str(md), "--output-json", str(js)]) == 0
    assert json.loads(js.read_text())["missed_failures"] == 1
    assert "Miss rate: 50.0%" in md.read_text()
