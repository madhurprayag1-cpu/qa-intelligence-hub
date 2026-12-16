"""Unit tests for scripts/slo_report.py (readiness SLO error-budget report, S18)."""

import importlib.util
import json
import math
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
_SPEC = importlib.util.spec_from_file_location("slo_report", REPO_ROOT / "scripts" / "slo_report.py")
slo = importlib.util.module_from_spec(_SPEC)
sys.modules["slo_report"] = slo  # dataclasses look the module up
_SPEC.loader.exec_module(slo)

NOW = datetime(2026, 12, 14, 12, 0, tzinfo=UTC)
TOKEN = "ghs_synthetic_token_value_123"
ENV = {"GITHUB_TOKEN": TOKEN, "GITHUB_REPOSITORY": "acme/hub"}


def run(conclusion="success", hours_ago=1.0, status="completed", branch="main"):
    created = (NOW - timedelta(hours=hours_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")
    return {"created_at": created, "status": status, "conclusion": conclusion, "head_branch": branch}


# ---- pure math -----------------------------------------------------------


def test_no_runs_reports_no_data_not_100_percent():
    r = slo.compute_budget([], 99.5, 30, NOW)
    assert (r.good, r.bad, r.total) == (0, 0, 0)
    assert r.availability_pct is None
    assert r.consumed_pct is None and r.remaining_pct is None and r.burn_rate is None
    assert r.status == "no data"


def test_all_failed_runs_exhaust_the_budget():
    r = slo.compute_budget([run("failure")] * 4 + [run("timed_out")], 99.5, 7, NOW)
    assert (r.good, r.bad) == (0, 5)
    assert r.availability_pct == 0.0
    assert r.burn_rate == pytest.approx(200.0)  # error rate 1.0 / budget 0.005
    assert r.consumed_pct == pytest.approx(20000.0)
    assert r.remaining_pct == pytest.approx(-19900.0)
    assert r.status == "exhausted"


def test_cancelled_skipped_and_unfinished_runs_are_ignored():
    runs = [
        run("success"),
        run("cancelled"),
        run("skipped"),
        run("neutral"),
        run(None, status="in_progress"),
        run("failure", status="queued"),
    ]
    r = slo.compute_budget(runs, 99.5, 7, NOW)
    assert (r.good, r.bad, r.ignored) == (1, 0, 5)
    assert r.availability_pct == 100.0
    assert r.consumed_pct == 0.0 and r.remaining_pct == 100.0 and r.burn_rate == 0.0
    assert r.status == "within budget"


def test_partial_budget_use_and_burn_rate():
    # 1 bad in 400: error rate 0.25%, half the 0.5% budget.
    r = slo.compute_budget([run("failure")] + [run("success")] * 399, 99.5, 30, NOW)
    assert r.availability_pct == pytest.approx(99.75)
    assert r.allowed_bad == pytest.approx(2.0)
    assert r.consumed_pct == pytest.approx(50.0)
    assert r.remaining_pct == pytest.approx(50.0)
    assert r.burn_rate == pytest.approx(0.5)
    assert r.est_bad_minutes == 10
    assert r.status == "within budget"


def test_budget_exactly_spent_is_still_within_budget():
    r = slo.compute_budget([run("failure")] + [run("success")] * 199, 99.5, 30, NOW)
    assert r.consumed_pct == pytest.approx(100.0)
    assert r.burn_rate == pytest.approx(1.0)
    assert r.status == "within budget"


def test_window_bounds_only_count_runs_inside_the_window():
    runs = [
        run("failure", hours_ago=24 * 8),
        run("success", hours_ago=24 * 6),
        run("success", hours_ago=-1),
        {"created_at": "garbage", "status": "completed", "conclusion": "failure"},
    ]
    week = slo.compute_budget(runs, 99.5, 7, NOW)
    month = slo.compute_budget(runs, 99.5, 30, NOW)
    assert (week.good, week.bad) == (1, 0)
    assert (month.good, month.bad) == (1, 1)


def test_budget_minutes_and_coverage():
    r = slo.compute_budget([run()] * 1008, 99.5, 7, NOW)
    assert r.budget_minutes == pytest.approx(50.4)  # 7 d * 1440 * 0.005
    assert r.expected_runs == 1008
    assert r.coverage_pct == pytest.approx(100.0)
    assert slo.compute_budget([], 99.5, 30, NOW).budget_minutes == pytest.approx(216.0)  # ~3.6 h


def test_hundred_percent_target_has_zero_budget():
    assert slo.compute_budget([run()], 100.0, 7, NOW).burn_rate == 0.0
    r = slo.compute_budget([run(), run("failure")], 100.0, 7, NOW)
    assert math.isinf(r.burn_rate) and math.isinf(r.consumed_pct)
    assert r.status == "exhausted"


@pytest.mark.parametrize("target, days", [(0.0, 7), (100.1, 7), (99.5, 0)])
def test_invalid_target_or_window_is_rejected(target, days):
    with pytest.raises(slo.SloInputError):
        slo.compute_budget([], target, days, NOW)


# ---- SLO document --------------------------------------------------------


def test_target_is_read_from_the_repository_slo_doc():
    """Regression guard: docs/SLO.md keeps a machine-readable readiness target."""
    assert slo.read_target((REPO_ROOT / "docs" / "SLO.md").read_text(encoding="utf-8")) == 99.5


@pytest.mark.parametrize("text", ["no table here", "| Readiness availability | x | about 99 | y |"])
def test_unreadable_target_is_an_input_error(text):
    with pytest.raises(slo.SloInputError):
        slo.read_target(text)


# ---- markdown and CLI ----------------------------------------------------


def test_markdown_lists_each_window_and_handles_no_data():
    reports = [slo.compute_budget([run("failure")], 99.5, 7, NOW), slo.compute_budget([], 99.5, 30, NOW)]
    md = slo.render_markdown(reports, "acme/hub", "uptime-probe.yml", NOW)
    assert "| 7 d | 0.000% | 0 / 1 |" in md
    assert "| 30 d | n/a | 0 / 0 |" in md and "no data" in md
    assert "Target **99.5%**" in md


class FakeGitHub:
    def __init__(self, runs, status=200):
        self.runs = runs
        self.status = status
        self.urls = []

    def __call__(self, url, headers):
        assert headers["Authorization"] == f"Bearer {TOKEN}"
        self.urls.append(url)
        if self.status != 200:
            return self.status, b""
        query = parse_qs(urlsplit(url).query)
        start, end = query["created"][0].split("..")
        day = [r for r in self.runs if start <= r["created_at"] <= end]
        page, per_page = int(query["page"][0]), int(query["per_page"][0])
        batch = day[(page - 1) * per_page : page * per_page]
        return 200, json.dumps({"workflow_runs": batch}).encode()


def test_main_fetches_day_by_day_pages_and_filters_branch(capsys):
    runs = [run("success", hours_ago=0.1 * i) for i in range(150)]  # >1 page in one day
    runs += [run("failure", hours_ago=2), run("failure", hours_ago=3, branch="feature/x")]
    fake = FakeGitHub(runs)
    assert slo.main(["--windows", "7,30"], env=ENV, get=fake, now=NOW) == slo.EXIT_OK
    out = capsys.readouterr().out
    assert "| 7 d |" in out and "| 30 d |" in out
    assert "150 / 1" in out  # feature-branch failure excluded
    assert all("/actions/workflows/uptime-probe.yml/runs?" in u for u in fake.urls)
    assert len({parse_qs(urlsplit(u).query)["created"][0] for u in fake.urls}) == 31


def test_main_api_error_exits_1_without_leaking_token(capsys):
    assert slo.main([], env=ENV, get=FakeGitHub([], status=403), now=NOW) == slo.EXIT_API_ERROR
    err = capsys.readouterr().err
    assert "HTTP 403" in err and TOKEN not in err


@pytest.mark.parametrize(
    "env, argv",
    [
        ({"GITHUB_REPOSITORY": "acme/hub"}, []),
        ({"GITHUB_TOKEN": TOKEN, "GITHUB_REPOSITORY": "not a repo"}, []),
        (ENV, ["--windows", "0"]),
        (ENV, ["--workflow", "../x"]),
    ],
)
def test_main_bad_input_exits_2(env, argv):
    assert slo.main(argv, env=env, get=FakeGitHub([]), now=NOW) == slo.EXIT_BAD_INPUT


def test_slo_report_workflow_is_read_only_and_bounded():
    text = (REPO_ROOT / ".github" / "workflows" / "slo-report.yml").read_text(encoding="utf-8")
    assert "actions: read" in text and "contents: read" in text
    assert ": write" not in text
    assert "timeout-minutes:" in text
    assert "scripts/slo_report.py" in text and "GITHUB_STEP_SUMMARY" in text
