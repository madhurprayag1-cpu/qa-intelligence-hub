"""Unit tests for qa-engine/qa_value_metrics.py (synthetic inputs only, no network)."""

from __future__ import annotations

import json
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Sequence

import pytest

import qa_value_metrics as qvm

NOW = datetime(2026, 12, 14, 12, 0, tzinfo=timezone.utc)


def _write(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")


def _art(root: Path, name: str, run_id: int, file_name: str, data: Any) -> None:
    _write(root / qvm.ARTIFACTS_DIR / name / str(run_id) / file_name, data)


def _metrics(report: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    return {m["id"]: m for s in report["sections"] for m in s["metrics"]}


JUNIT_TWO_FAILURES = """<testsuite>
  <testcase classname="tests.api.test_bookings" name="test_a"><failure message="x"/></testcase>
  <testcase classname="tests.ui_unrelated.test_other" name="test_b"><failure message="y"/></testcase>
  <testcase classname="tests.api.test_bookings" name="test_ok"/>
</testsuite>"""


@pytest.fixture()
def inputs(tmp_path: Path) -> Path:
    _write(
        tmp_path / qvm.HISTORY_FILE,
        {
            "repository": "example/repo",
            "window_days": 14,
            "source": {"ci_run_id": "10", "ci_run_url": "https://example.invalid/runs/10", "revision": "abc"},
            "mutation_runs": [{"id": 12, "head_sha": "abcdef123"}],
            "ci_runs": [
                {"id": 10, "event": "push", "conclusion": "success"},
                {"id": 9, "event": "push", "conclusion": "failure"},
                {"id": 8, "event": "push", "conclusion": "cancelled"},
                {"id": 7, "event": "pull_request", "conclusion": "failure"},
            ],
            "timed_runs": [
                {
                    "id": 7,
                    "jobs": [
                        {
                            "name": "backend",
                            "conclusion": "success",
                            "started_at": "2026-12-14T10:00:00Z",
                            "completed_at": "2026-12-14T10:10:00Z",
                        },
                        {
                            "name": "regression-fast-lane",
                            "conclusion": "success",
                            "started_at": "2026-12-14T10:00:00Z",
                            "completed_at": "2026-12-14T10:04:00Z",
                        },
                    ],
                },
                {
                    "id": 6,
                    "jobs": [  # fast lane failed: excluded, never guessed
                        {
                            "name": "backend",
                            "conclusion": "success",
                            "started_at": "2026-12-14T10:00:00Z",
                            "completed_at": "2026-12-14T10:10:00Z",
                        },
                        {
                            "name": "regression-fast-lane",
                            "conclusion": "failure",
                            "started_at": "2026-12-14T10:00:00Z",
                            "completed_at": "2026-12-14T10:01:00Z",
                        },
                    ],
                },
            ],
            "merged_prs": [
                {"number": 1, "created_at": "2026-12-10T00:00:00Z", "merged_at": "2026-12-10T02:00:00Z"},
                {"number": 2, "created_at": "2026-12-10T00:00:00Z", "merged_at": "2026-12-10T04:00:00Z"},
                {"number": 3, "created_at": "2026-12-10T00:00:00Z", "merged_at": "2026-12-11T00:00:00Z"},
            ],
            "deployments": [{"environment": "Production"}] * 4 + [{"environment": "Preview"}] * 3,
        },
    )
    _art(
        tmp_path, "flaky-test-report", 10, "flaky-report.json", {"runs_analyzed": 5, "flaky_tests": [{"test_id": "t1"}]}
    )
    _art(
        tmp_path,
        "flaky-test-report",
        10,
        "history.json",
        {"runs": [{"results": {"t1": "pass", "t2": "pass"}}, {"results": {"t3": "fail", "t4": "pass"}}]},
    )
    _art(tmp_path, "failure-triage", 10, "failure-triage.json", {"failed_tests": 6, "clusters": [{}, {}]})
    _art(tmp_path, "failure-triage", 7, "failure-triage.json", {"failed_tests": 4, "clusters": [{}]})
    _art(tmp_path, "regression-fast-lane", 7, "plan.json", {"targets": ["tests/api/"], "full_suite": False})
    _art(tmp_path, "ci-evidence-backend", 7, "pytest-report.xml", JUNIT_TWO_FAILURES)
    _art(
        tmp_path,
        "requirement-traceability",
        10,
        "traceability.json",
        {
            "requirements": [
                {"status": "COVERED"},
                {"status": "COVERED"},
                {"status": "FAILING"},
                {"status": "NO TESTS"},
            ],
            "gaps": [{"id": "REQ-9"}],
            "block_risks": ["HIGH", "CRITICAL"],
        },
    )
    _art(
        tmp_path,
        "api-fuzz",
        11,
        "summary.json",
        {
            "test_cases": {"generated": 250},
            "operations": {"tested": 40, "total": 42},
            "new_findings": [],
            "known_findings": [{"id": "k"}],
        },
    )
    _art(tmp_path, "mutation-testing-evidence", 12, "mutmut-cicd-stats.json", {"killed": 75, "survived": 25})
    _art(tmp_path, qvm.MUTATION_ARTIFACT, 12, "mutation-report.json", {"scope": "full", "errors": [], "score": 0.8})
    return tmp_path


def test_build_computes_every_metric_from_its_source(inputs: Path) -> None:
    report = qvm.build(inputs, {"entries": [{"test_id": "q"}]}, now=NOW)
    m = _metrics(report)
    assert report["schema_version"] == 1 and report["window_days"] == 14
    assert report["source"]["ci_run_id"] == "10"
    assert [s["id"] for s in report["sections"]] == [
        "reliability",
        "triage",
        "speed",
        "coverage",
        "robustness",
        "delivery",
    ]
    assert m["flaky_tests"]["value"] == 1
    assert m["flaky_rate"]["value"] == 25.0  # 1 of 4 distinct tests in history
    assert m["quarantined_tests"]["value"] == 1
    assert m["main_pass_rate"]["value"] == 50.0  # cancelled runs are not counted
    assert m["failed_tests_triaged"]["value"] == 10
    assert m["failure_clusters"]["value"] == 3
    assert m["triage_reduction"]["value"] == 70.0
    assert m["fast_lane_minutes_saved"]["value"] == 6.0
    assert m["fast_lane_miss_rate"]["value"] == 50.0  # test_other is outside tests/api/
    assert m["requirements_total"]["value"] == 4
    assert m["requirements_covered"]["value"] == 50.0
    assert m["high_risk_gaps"]["value"] == 1
    assert m["fuzz_cases"]["value"] == 250
    assert m["fuzz_operations"]["value"] == 40
    assert m["fuzz_new_findings"]["value"] == 0
    assert m["fuzz_known_findings"]["value"] == 1
    assert m["mutation_score"]["value"] == 80.0
    assert m["mutation_score"]["source"].endswith("workflow run 12 (main @ abcdef1)")
    assert m["production_builds"]["value"] == 2.0  # 4 production builds in 2 weeks
    assert "not a deploy count" in m["production_builds"]["detail"]
    assert m["live_deploys"]["status"] == "na"  # builds alone do not prove a deploy
    assert m["pr_open_to_merge"]["value"] == 4.0
    assert "not when the change goes live" in m["pr_open_to_merge"]["detail"]
    assert m["live_change_failure_rate"]["status"] == "na"
    assert m["escaped_defects"]["status"] == "na"


OLD, NEW, NEXT = "a" * 40, "b" * 40, "c" * 40
REVISION_ONLY = ["deployed-revision"]


def _delivery(root: Path, runs: List[Dict[str, Any]], builds: int = 3) -> Dict[str, Dict[str, Any]]:
    """Delivery metrics for smoke runs given as day, served revision and failed checks (no "served" = no report)."""
    history = []
    for rid, r in enumerate(runs, start=1):
        at = f"2026-12-{r['day']:02d}T00:00:00Z"
        failed = r.get("failed", [])
        event, conclusion = r.get("event", "schedule"), "failure" if failed else "success"
        history.append({"id": rid, "event": event, "conclusion": conclusion, "created_at": at})
        if "served" not in r:
            continue
        checks = [{"name": "api-health", "passed": True, "blocking": True}]
        checks += [{"name": n, "passed": False, "blocking": True} for n in failed]
        checks += [{"name": "ai-rate-limit-same-ip", "passed": False, "blocking": False}]  # a warning
        report = {
            "verdict": "FAIL" if failed else "PASS",
            "served_revision": r["served"],
            "generated_at": at,
            "checks": checks,
        }
        _art(root, qvm.SMOKE_ARTIFACT, rid, "deploy-smoke.json", report)
    _write(
        root / qvm.HISTORY_FILE,
        {
            "window_days": 14,
            "fetched_at": "2026-12-15T00:00:00+00:00",
            "deployments": [{"environment": "Production"}] * builds,
            "smoke_runs": history[::-1],  # the API lists the newest first
        },
    )
    return _metrics(qvm.build(root, None, now=NOW))


def test_three_builds_and_one_promotion_are_one_deploy(tmp_path: Path) -> None:
    m = _delivery(
        tmp_path,
        [{"day": 1, "served": OLD}, {"day": 7, "served": OLD}, {"day": 8, "served": NEW}, {"day": 9, "served": NEW}],
        builds=3,
    )
    assert m["production_builds"]["value"] == 1.5  # 3 builds in 2 weeks
    assert m["live_deploys"]["value"] == 0.5  # 1 deploy in 2 observed weeks
    assert m["live_deploys"]["detail"].startswith("1 new revision(s) seen live in 4 smoke runs over 14.0 days")


def test_builds_without_a_promotion_are_zero_deploys(tmp_path: Path) -> None:
    m = _delivery(tmp_path, [{"day": 1, "served": OLD}, {"day": 14, "served": OLD}], builds=3)
    assert m["live_deploys"]["value"] == 0


def test_revision_only_smoke_failure_is_not_a_failed_change(tmp_path: Path) -> None:
    m = _delivery(
        tmp_path,
        [
            {"day": 1, "served": OLD, "event": "deployment_status", "failed": REVISION_ONLY},
            {"day": 2, "served": "unknown", "event": "deployment_status", "failed": REVISION_ONLY},
            {"day": 3, "served": NEW, "event": "repository_dispatch"},
        ],
    )
    assert m["live_change_failure_rate"]["value"] == 0
    assert m["live_change_failure_rate"]["detail"].startswith("0 of 2 revision(s) seen live failed")


@pytest.mark.parametrize("failed", (["db-backed-airports"], ["db-backed-airports", *REVISION_ONLY]))
def test_real_smoke_failure_is_a_failed_change_once_per_revision(tmp_path: Path, failed: List[str]) -> None:
    m = _delivery(
        tmp_path,
        [
            {"day": 1, "served": OLD},
            {"day": 3, "served": NEW, "failed": failed},
            {"day": 4, "served": NEW, "failed": failed},
        ],
    )
    assert m["live_change_failure_rate"]["value"] == 50.0  # 1 of 2 live revisions, not 2 of 3 runs


@pytest.mark.parametrize("extra", ({"served": "unknown", "failed": ["api-health"]}, {"failed": ["no report"]}))
def test_failure_of_an_unknown_revision_makes_the_rate_na(tmp_path: Path, extra: Dict[str, Any]) -> None:
    m = _delivery(tmp_path, [{"day": 1, "served": OLD}, {"day": 3, **extra}])
    assert m["live_change_failure_rate"]["status"] == "na"
    assert "1 failed smoke run(s) do not say which revision was live" in m["live_change_failure_rate"]["detail"]


def test_smoke_runs_that_do_not_watch_production_are_ignored(tmp_path: Path) -> None:
    m = _delivery(
        tmp_path,
        [
            {"day": 1, "served": OLD},
            {"day": 2, "served": NEW, "event": "pull_request", "failed": ["new-check"]},
            {"day": 3, "served": NEXT, "event": "workflow_dispatch", "failed": ["api-health"]},
        ],
    )
    assert m["live_deploys"]["value"] == 0
    assert m["live_change_failure_rate"]["value"] == 0


def test_less_than_a_week_of_smoke_reports_gives_no_weekly_rate(tmp_path: Path) -> None:
    m = _delivery(tmp_path, [{"day": 13, "served": OLD}, {"day": 14, "served": NEW}])
    assert m["live_deploys"]["status"] == "na"
    assert "cover 2.0 days" in m["live_deploys"]["detail"]


def test_fetch_smoke_downloads_only_available_production_reports(tmp_path: Path) -> None:
    def art(run: int, expired: bool = False) -> Dict[str, Any]:
        return {
            "name": qvm.SMOKE_ARTIFACT,
            "workflow_run": {"id": run},
            "created_at": "2026-12-13T00:00:00Z",
            "expired": expired,
        }

    calls: List[Sequence[str]] = []

    def fake(args: Sequence[str]) -> str:
        calls.append(args)
        return json.dumps({"artifacts": [art(5), art(4), art(3, expired=True), art(2)]}) if args[0] == "api" else ""

    events = {5: "schedule", 4: "pull_request", 3: "schedule", 2: "deployment_status", 1: "schedule"}
    runs = [{"id": i, "event": e} for i, e in events.items()]
    since = datetime(2026, 12, 1, tzinfo=timezone.utc)
    assert qvm._fetch_smoke(fake, "example/repo", tmp_path, runs, since) == [5, 2]
    assert f"name={qvm.SMOKE_ARTIFACT}&per_page=100" in calls[0][1]


def test_missing_inputs_are_na_with_a_reason_never_zero(tmp_path: Path) -> None:
    report = qvm.build(tmp_path, None, now=NOW)
    m = _metrics(report)
    assert all(x["status"] == "na" and x["display"] == "N/A" and x["value"] is None and x["detail"] for x in m.values())


def test_no_failures_gives_na_ratios_not_fake_percentages(tmp_path: Path) -> None:
    _art(tmp_path, "failure-triage", 5, "failure-triage.json", {"failed_tests": 0, "clusters": []})
    m = _metrics(qvm.build(tmp_path, None, now=NOW))
    assert m["failed_tests_triaged"]["value"] == 0
    assert m["triage_reduction"]["status"] == "na"


def test_unreadable_artifact_is_ignored(tmp_path: Path) -> None:
    _art(tmp_path, "requirement-traceability", 3, "traceability.json", "{not json")
    _art(tmp_path, "mutation-testing-evidence", 3, "mutation-report.json", "{not json")
    _art(tmp_path, "mutation-testing-evidence", 3, "mutmut-cicd-stats.json", {"killed": 75, "survived": 25})
    _art(tmp_path, qvm.MUTATION_ARTIFACT, 3, "mutation-scope.json", {"scope": "full"})
    _write(tmp_path / qvm.HISTORY_FILE, {"mutation_runs": [{"id": 3}]})
    m = _metrics(qvm.build(tmp_path, None, now=NOW))
    assert m["requirements_total"]["status"] == "na"
    assert m["mutation_score"]["value"] == 75.0


def test_mutation_score_prefers_explicit_score(tmp_path: Path) -> None:
    legacy = {"mutation_score": 81.5, "killed": 1, "survived": 1}
    _write(tmp_path / "mutation-score.json", legacy)
    assert qvm._mutation_report_score(tmp_path) is None
    _write(tmp_path / "mutation-scope.json", {"scope": "full"})
    assert qvm._mutation_report_score(tmp_path) == 81.5
    assert qvm._mutation_score({"killed": 0, "survived": 0}) is None
    for ratio, expected in ((0, 0.0), (1, 100.0), (0.01, 1.0)):
        _write(tmp_path / "mutation-report.json", {"scope": "full", "errors": [], "score": ratio})
        assert qvm._mutation_report_score(tmp_path) == expected
    for bad in (True, False, None, "0.8", float("inf"), -0.1, 1.1):
        _write(tmp_path / "mutation-report.json", {"scope": "full", "errors": [], "score": bad})
        assert qvm._mutation_report_score(tmp_path) is None
    (tmp_path / "mutation-score.json").unlink()
    assert qvm._mutation_report_score(tmp_path) is None


def test_markdown_lists_every_metric(inputs: Path) -> None:
    report = qvm.build(inputs, None, now=NOW)
    md = qvm.render_markdown(report)
    assert md.count("\n| ") == 2 + sum(len(s["metrics"]) for s in report["sections"]) - 1


def test_select_artifacts_respects_window_expiry_main_and_pairs() -> None:
    def art(name: str, run: int, created: str = "2026-12-13T00:00:00Z", expired: bool = False) -> Dict[str, Any]:
        return {"name": name, "workflow_run": {"id": run}, "created_at": created, "expired": expired}

    artifacts = [
        art("flaky-test-report", 30),  # PR run: skipped, main only
        art("flaky-test-report", 20),
        art("flaky-test-report", 10),  # older main copy: limit 1
        art("failure-triage", 30),
        art("api-fuzz", 25, expired=True),
        art("requirement-traceability", 5, created="2026-10-01T00:00:00Z"),  # outside window
        art("regression-fast-lane", 30),
        art("regression-fast-lane", 29),  # no backend JUnit: unpaired
        art("ci-evidence-backend", 30),
    ]
    since = datetime(2026, 12, 1, tzinfo=timezone.utc)
    chosen = qvm.select_artifacts(artifacts, since, main_runs=[20, 10])
    assert chosen == {
        "flaky-test-report": [20],
        "failure-triage": [30],
        "regression-fast-lane": [30],
        "ci-evidence-backend": [30],
    }


def test_fetch_history_pages_filters_and_keeps_only_needed_fields(tmp_path: Path) -> None:
    calls: List[Sequence[str]] = []
    pr = {
        "number": 4,
        "created_at": "2026-12-12T00:00:00Z",
        "merged_at": "2026-12-12T01:00:00Z",
        "updated_at": "2026-12-12T01:00:00Z",
        "title": "x",
    }
    closed_unmerged = {**pr, "number": 5, "merged_at": None}
    run = {
        "id": 1,
        "event": "pull_request",
        "conclusion": "success",
        "created_at": "2026-12-13T00:00:00Z",
        "head_branch": "feature",
        "head_sha": "s",
    }
    old = {**run, "id": 0, "created_at": "2026-01-01T00:00:00Z"}
    responses: Dict[str, Any] = {
        "pulls": [pr, closed_unmerged],
        "ci.yml": {"workflow_runs": [run, old]},
        "post-deploy-smoke.yml": {"workflow_runs": []},
        "deployments": [{"environment": "Production", "sha": "s", "created_at": "2026-12-13T00:00:00Z"}],
        "/jobs": {
            "jobs": [
                {
                    "name": "backend",
                    "started_at": "2026-12-13T00:00:00Z",
                    "completed_at": "2026-12-13T00:01:00Z",
                    "conclusion": "success",
                    "steps": ["dropped"],
                }
            ]
        },
    }

    def fake(args: Sequence[str]) -> str:
        calls.append(args)
        key = next(k for k in responses if k in args[1])
        return json.dumps(responses[key])

    history = qvm.fetch_history(fake, "example/repo", 30, NOW)
    assert [p["number"] for p in history["merged_prs"]] == [4]
    assert [r["id"] for r in history["ci_runs"]] == [1]
    assert history["timed_runs"] == [
        {
            "id": 1,
            "jobs": [
                {
                    "name": "backend",
                    "started_at": "2026-12-13T00:00:00Z",
                    "completed_at": "2026-12-13T00:01:00Z",
                    "conclusion": "success",
                },
            ],
        },
    ]
    assert all("per_page=100" in c[1] for c in calls)

    # Exercise the loss-of-score regression through the actual fetch/build path.
    def candidate(rid: int, **overrides: Any) -> Dict[str, Any]:
        return {
            **run,
            "id": rid,
            "event": "schedule",
            "head_branch": "main",
            "head_sha": f"{rid:040x}",
            **overrides,
        }

    candidates = [
        candidate(19, event="pull_request"),
        candidate(18, head_branch="feature"),
        candidate(17),  # expired
        candidate(16, created_at="2026-10-01T00:00:00Z"),  # outside window
        candidate(15),  # download fails
        candidate(14),  # explicit diff scope
        candidate(13),  # incomplete, despite numeric score
        candidate(12),  # no score
        candidate(11, event="workflow_dispatch", conclusion="failure"),
        candidate(10),
    ]
    artifacts = [
        {
            "name": qvm.MUTATION_ARTIFACT,
            "workflow_run": {"id": c["id"]},
            "created_at": c["created_at"],
            "expired": c["id"] == 17,
        }
        for c in candidates
    ]
    responses["mutation-testing.yml"] = {"workflow_runs": candidates}
    responses["api-fuzz.yml"] = {"workflow_runs": []}
    responses["/actions/artifacts"] = {"artifacts": artifacts}

    for newest_score, older_score, winner, attempts in (
        (None, 0.801, 10, [15, 14, 13, 12, 11, 10]),
        (0.0, 0.801, 11, [15, 14, 13, 12, 11]),
        (None, None, None, [15, 14, 13, 12, 11, 10]),
    ):
        out = tmp_path / f"download-{winner}"
        # Stale evidence must not be rediscovered by walking folders.
        _art(out, qvm.MUTATION_ARTIFACT, 100, "mutation-report.json", {"scope": "full", "errors": [], "score": 0.9})
        downloads: List[int] = []

        def fake_fetch(args: Sequence[str]) -> str:
            if args[0] != "run":
                return fake(args)
            rid = int(args[2])
            downloads.append(rid)
            if rid == 15:
                raise subprocess.CalledProcessError(1, args)
            scores = {14: 0.91, 13: 0.99, 12: None, 11: newest_score, 10: older_score}
            _art(
                out,
                qvm.MUTATION_ARTIFACT,
                rid,
                "mutation-report.json",
                {
                    "scope": "diff" if rid == 14 else "full",
                    "errors": ["incomplete"] if rid == 13 else [],
                    "score": scores[rid],
                },
            )
            return ""

        fetched = qvm.fetch(fake_fetch, "example/repo", 30, out, now=NOW)
        measured = _metrics(qvm.build(out, None, now=NOW))["mutation_score"]
        assert downloads == attempts
        if winner is None:
            assert fetched["mutation_runs"] == []
            assert measured["value"] is None and measured["display"] == "N/A"
        else:
            assert fetched["mutation_runs"][0]["id"] == winner
            assert measured["value"] == (0 if winner == 11 else 80.1)
            assert f"workflow run {winner} (main @" in measured["source"]


def test_cli_build_writes_json_and_markdown(inputs: Path, tmp_path: Path) -> None:
    out, md = tmp_path / "out" / "m.json", tmp_path / "out" / "m.md"
    assert (
        qvm.main(
            [
                "build",
                "--input",
                str(inputs),
                "--quarantine",
                str(tmp_path / "missing.json"),
                "--output-json",
                str(out),
                "--output-markdown",
                str(md),
            ]
        )
        == 0
    )
    data = json.loads(out.read_text())
    assert _metrics(data)["quarantined_tests"]["status"] == "na"
    assert "QA value metrics" in md.read_text()


@pytest.mark.parametrize("checks", (None, "text", {"name": "api-health"}, [None, "api-health"], "missing"))
def test_report_without_a_usable_check_list_does_not_stop_the_build(tmp_path: Path, checks: Any) -> None:
    _delivery(tmp_path, [{"day": 1, "served": OLD}, {"day": 3, "served": NEW, "failed": ["api-health"]}])
    path = tmp_path / qvm.ARTIFACTS_DIR / qvm.SMOKE_ARTIFACT / "2" / "deploy-smoke.json"
    report = json.loads(path.read_text(encoding="utf-8")) | {"checks": checks}
    if checks == "missing":
        del report["checks"]
    path.write_text(json.dumps(report), encoding="utf-8")

    m = _metrics(qvm.build(tmp_path, None, now=NOW))

    # The report says FAIL and names no reason, so it counts as a failure.
    assert m["live_change_failure_rate"]["value"] == 50.0


def test_short_and_full_form_of_one_revision_count_once(tmp_path: Path) -> None:
    m = _delivery(
        tmp_path,
        [
            {"day": 1, "served": OLD[:7]},
            {"day": 2, "served": OLD},
            {"day": 4, "served": NEW, "failed": ["api-health"]},
            {"day": 5, "served": NEW[:12]},
        ],
    )
    assert m["live_deploys"]["detail"].startswith("1 new revision(s)")
    assert m["live_change_failure_rate"]["detail"].startswith("1 of 2 revision(s)")


def test_short_form_that_fits_two_revisions_is_not_merged(tmp_path: Path) -> None:
    first, second = "a" * 39 + "1", "a" * 39 + "2"
    m = _delivery(tmp_path, [{"day": 1, "served": first}, {"day": 2, "served": second}, {"day": 3, "served": "a" * 7}])
    assert m["live_change_failure_rate"]["detail"].startswith("0 of 3 revision(s)")


def test_passing_run_without_a_readable_report_is_named(tmp_path: Path) -> None:
    m = _delivery(tmp_path, [{"day": 1, "served": OLD}, {"day": 3}, {"day": 4, "served": NEW}])
    for name in ("live_deploys", "live_change_failure_rate"):
        assert m[name]["status"] == "ok"
        assert "1 passing smoke run(s) had no readable report" in m[name]["detail"], name
    m = _delivery(tmp_path / "all", [{"day": 1, "served": OLD}, {"day": 4, "served": NEW}])
    assert "no readable report" not in m["live_deploys"]["detail"]


def test_failed_download_is_not_reported_as_a_missing_artifact(tmp_path: Path) -> None:
    def art(name: str, run: int) -> Dict[str, Any]:
        return {"name": name, "workflow_run": {"id": run}, "created_at": "2026-12-13T00:00:00Z", "expired": False}

    names = ("requirement-traceability", "failure-triage", "api-fuzz", "flaky-test-report")
    listed = [art(name, 7) for name in names] + [art(qvm.SMOKE_ARTIFACT, 8)]
    ci_run = {"id": 7, "event": "push", "head_branch": "main", "created_at": "2026-12-13T00:00:00Z"}
    smoke_run = {"id": 8, "event": "schedule", "conclusion": "success", "created_at": "2026-12-13T00:00:00Z"}

    def fake(args: Sequence[str]) -> str:
        if args[0] == "run":
            raise subprocess.CalledProcessError(1, "gh", stderr="server error")
        if "/actions/artifacts" in args[1]:
            wanted = [a for a in listed if "?name=" not in args[1] or a["name"] in args[1]]
            return json.dumps({"artifacts": wanted})
        if "/workflows/" in args[1]:
            runs = [smoke_run] if "post-deploy-smoke" in args[1] else [ci_run] if "ci.yml" in args[1] else []
            return json.dumps({"workflow_runs": runs})
        return "[]"

    history = qvm.fetch(fake, "example/repo", 30, tmp_path, now=NOW)
    assert history["downloaded_artifacts"] == {}
    assert history["failed_downloads"] == {name: [7] for name in names} | {qvm.SMOKE_ARTIFACT: [8]}

    m = _metrics(qvm.build(tmp_path, None, now=NOW))
    for metric_id, name in {
        "requirements_total": names[0],
        "failed_tests_triaged": names[1],
        "fuzz_cases": names[2],
        "flaky_tests": names[3],
        "live_deploys": qvm.SMOKE_ARTIFACT,
    }.items():
        assert m[metric_id]["status"] == "na"
        assert f"could not download the {name} artifact of 1 run(s)" in m[metric_id]["detail"], metric_id
        assert "found" not in m[metric_id]["detail"], metric_id
