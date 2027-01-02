"""Retained history records exact cases, observed statuses and evidence gaps."""

import json

import pytest

from app.core import evidence_explorer as ee
from app.core.test_history import _index, get_test_history
from app.schemas.qa import QaTestHistory

ID = "pytest::tests.api.test_price::test_total[USD]"
STABLE_BROWSER = "playwright::booking/a.spec.ts::[chromium] > valid booking"


@pytest.fixture
def evidence_dir(tmp_path, monkeypatch):
    directory = tmp_path / ".qa" / "evidence"
    directory.mkdir(parents=True)
    monkeypatch.setattr(ee, "_REPO_ROOT", tmp_path)
    _index.cache_clear()
    yield directory
    _index.cache_clear()


def _run(directory, n, sha, records):
    run_id = f"RUN-{n}"
    data = {
        "run_id": run_id,
        "timestamp": f"2026-12-{n:02d}T10:00:00Z",
        "commit_sha": sha,
        "source": {"workflow_run_url": f"https://github.com/madhurprayag1-cpu/qa-intelligence-hub/actions/runs/{n}"},
        "records": records,
    }
    (directory / f"{run_id}.json").write_text(json.dumps(data), encoding="utf-8")
    return data


def _record(status, test_id=ID, **extra):
    return {"test_id": test_id, "status": status, **extra}


@pytest.mark.parametrize("limit", [10, 20, 30, 50])
def test_history_orders_real_runs_and_links_exact_revision(evidence_dir, limit):
    latest = _run(evidence_dir, 3, "b" * 40, [_record("PASS")])
    _run(evidence_dir, 1, "a" * 40, [_record("FLAKY", attempts=[{"retry": 0, "status": "failed"}])])
    _run(evidence_dir, 2, "a" * 40, [_record("FAIL", failure_reason="assert 12 == 13")])
    (evidence_dir / "latest_evidence.json").write_text(json.dumps(latest), encoding="utf-8")
    response = get_test_history(ID, limit=limit)
    assert QaTestHistory.model_validate(response)
    assert response["retained_runs"] == response["scanned_runs"] == response["matched_runs"] == 3
    assert not response["history_complete"]
    assert [row["status"] for row in response["items"]] == ["PASS", "FAIL", "FLAKY"]
    assert response["items"][0]["compare_url"].endswith(f"{'a' * 40}...{'b' * 40}")
    assert response["items"][1]["failure_reason"] == "Failure recorded; inspect original CI evidence."
    assert response["items"][1]["detail_available"]
    assert response["items"][0]["attempts"] is None
    assert response["items"][2]["attempts"][0]["status"] == "failed"


def test_exact_parameter_case_and_missing_runs(evidence_dir):
    _run(evidence_dir, 1, "a" * 40, [_record("PASS", ID.lower())])
    _run(evidence_dir, 2, "b" * 40, [_record("FAIL")])
    _run(evidence_dir, 3, "c" * 40, [_record("PASS"), _record("PASS")])
    response = get_test_history(ID)
    assert response["matched_runs"] == 1
    assert [row["status"] for row in response["items"]] == ["NOT_RECORDED", "FAIL", "NOT_RECORDED"]
    assert response["items"][0]["test_id"] is None
    assert response["items"][0]["compare_url"] is None


def test_stable_browser_id_survives_line_change(evidence_dir):
    _run(
        evidence_dir,
        1,
        "a" * 40,
        [_record("FAIL", "playwright::a.spec.ts:12::valid booking", stable_test_id=STABLE_BROWSER)],
    )
    _run(
        evidence_dir,
        2,
        "b" * 40,
        [_record("PASS", "playwright::a.spec.ts:42::valid booking", stable_test_id=STABLE_BROWSER)],
    )
    result = get_test_history(STABLE_BROWSER)
    assert result["matched_runs"] == 2
    assert [row["test_id"] for row in result["items"]] == [
        "playwright::a.spec.ts:42::valid booking",
        "playwright::a.spec.ts:12::valid booking",
    ]


def test_same_sha_flip_has_no_compare_and_cache_invalidates(evidence_dir):
    _run(evidence_dir, 1, "a" * 40, [_record("FAIL")])
    assert get_test_history(ID)["matched_runs"] == 1
    _run(evidence_dir, 2, "a" * 40, [_record("PASS")])
    result = get_test_history(ID)
    assert result["matched_runs"] == 2
    assert result["items"][0]["transition_from_run_id"] == "RUN-1"
    assert result["items"][0]["compare_url"] is None


def test_unreadable_snapshot_and_invalid_window(evidence_dir):
    (evidence_dir / "RUN-broken.json").write_text("invalid", encoding="utf-8")
    result = get_test_history(ID)
    assert result["unreadable_files"] == 1
    assert result["retained_runs"] == 0
    with pytest.raises(ValueError):
        get_test_history(ID, 11)


def test_history_api_contract_and_window_validation(evidence_dir):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from app.routers.qa.evidence import router

    _run(evidence_dir, 1, "a" * 40, [_record("PASS")])
    app = FastAPI()
    app.include_router(router, prefix="/qa")
    with TestClient(app) as client:
        result = client.get("/qa/test-history", params={"test_id": ID, "limit": 20})
        assert result.status_code == 200
        assert result.json()["items"][0]["test_id"] == ID
        assert client.get("/qa/test-history", params={"test_id": ID, "limit": 11}).status_code == 422
        assert client.get("/qa/test-history", params={"test_id": "", "limit": 10}).status_code == 422


def _compact(directory, n, sha, attempt, records, **overrides):
    import base64
    import gzip

    directory = directory.parent / "test-history"
    directory.mkdir(exist_ok=True)
    identity = f"RUN-CI-{n}-{sha[:8].upper()}" + (f"-A{attempt}" if attempt > 1 else "")
    data = {
        "run_id": identity,
        "timestamp": f"2026-12-24T10:00:{attempt:02d}Z",
        "commit_sha": sha,
        "source": {
            "workflow_run_id": n,
            "run_attempt": attempt,
            "tested_revision": sha,
            "workflow_run_url": f"https://github.com/madhurprayag1-cpu/qa-intelligence-hub/actions/runs/{n}/attempts/{attempt}",
        },
        "records": records,
        **overrides,
    }
    encoded = base64.b64encode(gzip.compress(json.dumps(data).encode("utf-8"))).decode("ascii")
    (directory / f"{identity}.json.gz.b64").write_text(encoded, encoding="utf-8")
    return data


def test_compact_red_green_attempts_are_distinct_and_summary_only(evidence_dir):
    _compact(evidence_dir, 10, "b" * 40, 1, [_record("FAIL", failure_reason="private raw diagnostic")])
    _compact(evidence_dir, 10, "b" * 40, 2, [_record("PASS", flaky=True)])
    result = get_test_history(ID)
    assert result["retained_runs"] == 2
    assert [row["run_attempt"] for row in result["items"]] == [2, 1]
    assert not any(row["detail_available"] for row in result["items"])
    assert result["items"][0]["flaky"]
    assert result["items"][0]["compare_url"] is None
    assert result["items"][0]["transition_from_run_id"] == result["items"][1]["run_id"]
    assert "private raw diagnostic" not in str(result)
    assert result["items"][1]["run_url"].endswith("/attempts/1")


def test_compact_identity_mismatch_is_not_published(evidence_dir):
    _compact(evidence_dir, 10, "b" * 40, 1, [_record("PASS")], run_id="wrong")
    result = get_test_history(ID)
    assert result["retained_runs"] == 0 and result["unreadable_files"] == 1


def test_same_run_prefers_full_canonical_details(evidence_dir):
    data = _compact(evidence_dir, 10, "b" * 40, 1, [_record("PASS")])
    (evidence_dir / f"{data['run_id']}.json").write_text(json.dumps(data), encoding="utf-8")
    result = get_test_history(ID)
    assert result["retained_runs"] == 1
    assert result["items"][0]["detail_available"]


def test_evidence_gap_is_not_product_failure_or_flake(evidence_dir):
    _compact(
        evidence_dir,
        10,
        "a" * 40,
        1,
        [_record("FAIL", evidence_gap=True, flaky=True, failure_reason="unsafe raw data")],
    )
    _compact(evidence_dir, 11, "b" * 40, 2, [_record("PASS")])
    result = get_test_history(ID)
    older = result["items"][1]
    assert older["status"] == "FAIL"
    assert older["evidence_gap"] and not older["flaky"]
    assert "product failure not established" in older["failure_reason"]
    assert "unsafe raw data" not in str(result)
    assert result["items"][0]["transition_from_run_id"] is None
    assert result["items"][0]["compare_url"] is None


def test_summary_counts_only_recorded_runs_and_marks_fail_to_pass(evidence_dir):
    _run(evidence_dir, 5, "d" * 40, [_record("PASS")])
    _run(
        evidence_dir,
        4,
        "c" * 40,
        [_record("FLAKY", attempts=[{"retry": 0, "status": "failed"}, {"retry": 1, "status": "passed"}])],
    )
    _run(evidence_dir, 3, "c" * 40, [_record("PASS")])
    _run(evidence_dir, 2, "b" * 40, [_record("FAIL", failure_reason="x")])
    _run(evidence_dir, 1, "a" * 40, [_record("PASS", test_id="pytest::other::t")])
    summary = get_test_history(ID, limit=10)["summary"]
    assert summary == {
        "passed": 2,
        "failed": 1,
        "flaky": 1,
        "retried": 1,
        "evidence_gap": 0,
        "not_recorded": 1,
        "other": 0,
        "fail_to_pass": 1,
    }


def test_summary_is_empty_without_retained_runs(evidence_dir):
    summary = get_test_history(ID, limit=10)["summary"]
    assert set(summary.values()) == {0}


def _changes_file(evidence_dir, older, newer, files, truncated=False):
    pair = {
        "commit_count": 2,
        "commits": [{"sha": "e" * 40, "subject": "fix: price rounding (#77)", "pr": 77}],
        "changed_files": files,
        "files_truncated": truncated,
    }
    path = evidence_dir.parent / "run-changes.json"
    path.write_text(json.dumps({"schema": 1, "pairs": {f"{older}..{newer}": pair}}), encoding="utf-8")
    _index.cache_clear()


def _fail_then_pass(evidence_dir, older_sha="a" * 40, newer_sha="b" * 40):
    _run(
        evidence_dir,
        1,
        older_sha,
        [_record("FAIL", failure_reason="boom\x00", expected="total 150.00", actual="total 149.99")],
    )
    _run(evidence_dir, 2, newer_sha, [_record("PASS", expected="total 150.00", actual="total 150.00")])
    return get_test_history(ID, limit=10)["items"][0]


def test_fail_to_pass_names_test_file_change_as_likely_cause_not_proof(evidence_dir):
    _changes_file(evidence_dir, "a" * 40, "b" * 40, ["tests/api/test_price.py", "README.md"])
    item = _fail_then_pass(evidence_dir)
    explanation = item["explanation"]
    assert QaTestHistory.model_validate(get_test_history(ID, limit=10))
    assert explanation["test_file_changed"] is True
    assert explanation["likely_cause"].startswith("Likely cause: the test's own file changed")
    assert "Not proven" in explanation["likely_cause"]
    assert explanation["commits"] == [{"sha": "e" * 40, "subject": "fix: price rounding (#77)", "pr": 77}]
    assert explanation["failed_run"]["result"]["actual"] == "total 149.99"
    assert explanation["passed_run"]["result"]["actual"] == "total 150.00"
    assert explanation["failed_run"]["failure_reason"] == "Failure recorded; inspect original CI evidence."


def test_fail_to_pass_other_code_changed_when_test_file_did_not(evidence_dir):
    _changes_file(evidence_dir, "a" * 40, "b" * 40, ["backend/app/price.py"])
    explanation = _fail_then_pass(evidence_dir)["explanation"]
    assert explanation["test_file_changed"] is False
    assert "test file did not" in explanation["likely_cause"]


def test_truncated_file_list_cannot_prove_test_file_unchanged(evidence_dir):
    _changes_file(evidence_dir, "a" * 40, "b" * 40, ["backend/app/price.py"], truncated=True)
    explanation = _fail_then_pass(evidence_dir)["explanation"]
    assert explanation["test_file_changed"] is None
    assert "not recorded" in explanation["likely_cause"]


def test_fail_to_pass_without_change_record_says_not_recorded(evidence_dir):
    explanation = _fail_then_pass(evidence_dir)["explanation"]
    assert explanation["commits"] == [] and explanation["commit_count"] is None
    assert explanation["likely_cause"].startswith("Cause not recorded")


def test_fail_to_pass_on_same_revision_points_to_flake_or_environment(evidence_dir):
    explanation = _fail_then_pass(evidence_dir, "a" * 40, "a" * 40)["explanation"]
    assert explanation["same_revision"] is True
    assert "flaky test or the environment" in explanation["likely_cause"]


def test_recorded_result_is_sanitized_and_missing_stays_null(evidence_dir):
    _run(evidence_dir, 1, "a" * 40, [_record("PASS", expected="ok\x1b[31m" + "x" * 500)])
    item = get_test_history(ID, limit=10)["items"][0]
    assert "\x1b" not in item["recorded_result"]["expected"]
    assert len(item["recorded_result"]["expected"]) == 200
    assert item["recorded_result"]["actual"] is None
    assert item["explanation"] is None


def test_trace_hint_links_run_page_and_artifact_never_a_per_test_link(evidence_dir):
    _run(evidence_dir, 1, "a" * 40, [_record("PASS")])
    item = get_test_history(ID, limit=10)["items"][0]
    assert item["trace"] == {
        "run_url": "https://github.com/madhurprayag1-cpu/qa-intelligence-hub/actions/runs/1",
        "artifact_name": "ci-evidence-backend",
        "per_test_link": False,
    }
    missing = get_test_history("pytest::nope::t", limit=10)["items"][0]
    assert missing["trace"] is None and missing["recorded_result"] is None


def test_class_based_pytest_id_resolves_to_its_module_file(evidence_dir):
    class_id = "pytest::tests.unit.test_router.TestRouter::test_pick"
    _changes_file(evidence_dir, "a" * 40, "b" * 40, ["tests/unit/test_router.py"])
    _run(evidence_dir, 1, "a" * 40, [_record("FAIL", test_id=class_id)])
    _run(evidence_dir, 2, "b" * 40, [_record("PASS", test_id=class_id)])
    explanation = get_test_history(class_id, limit=10)["items"][0]["explanation"]
    assert explanation["test_file_changed"] is True


def _trend(evidence_dir, statuses, **extra):
    for n, status in enumerate(statuses, start=1):
        if status is None:
            _run(evidence_dir, n, str(n % 10) * 40, [_record("PASS", test_id="pytest::other::t")])
        else:
            _run(evidence_dir, n, str(n % 10) * 40, [_record(status, **extra)])
    from app.core.test_history import get_trends

    return get_trends([ID])[ID]


@pytest.mark.parametrize(
    ("statuses", "direction"),
    [(["PASS"] * 7, "UP"), (["FAIL"] * 10, "DOWN"), (["PASS", "FAIL", "PASS"], "RIGHT")],
)
def test_trend_direction_and_counts(evidence_dir, statuses, direction):
    trend = _trend(evidence_dir, statuses)
    assert trend["direction"] == direction
    assert trend["runs_recorded"] == len(statuses)


def test_trend_skipped_flaky_and_unrecorded_runs_are_not_passes(evidence_dir):
    trend = _trend(evidence_dir, ["PASS", "SKIPPED", None, "FLAKY"])
    assert trend["direction"] == "RIGHT"
    assert (trend["passed"], trend["other"], trend["runs_recorded"]) == (1, 2, 3)


def test_trend_none_without_pass_or_fail_and_window_is_newest_ten(evidence_dir):
    assert _trend(evidence_dir, ["SKIPPED", None]) is None
    trend = _trend(evidence_dir, ["FAIL"] * 3 + ["PASS"] * 10)
    assert trend["direction"] == "UP" and trend["runs_recorded"] == 10


def test_test_page_items_carry_trend_without_internal_key(evidence_dir):
    _run(evidence_dir, 1, "a" * 40, [_record("FAIL")])
    latest = _run(evidence_dir, 2, "b" * 40, [_record("PASS")])
    (evidence_dir / "latest_evidence.json").write_text(json.dumps(latest), encoding="utf-8")
    page = ee.get_paginated_tests()
    item = page["items"][0]
    assert item["trend"]["direction"] == "RIGHT"
    assert "_history_id" not in item and page["tests"] == page["items"]


def test_trend_window_is_the_tests_own_recorded_runs_not_the_newest_global_runs(evidence_dir, monkeypatch):
    from app.core import test_history
    from app.core.test_history import get_trends

    monkeypatch.setattr(test_history, "_TREND_RUNS", 2)  # a global slice of 2 runs would see only the newest PASS

    _run(evidence_dir, 12, "c" * 40, [_record("PASS")])
    for n in range(2, 10):
        _run(evidence_dir, n, str(n % 10) * 40, [_record("PASS", test_id="pytest::other::t")])
    _run(evidence_dir, 1, "a" * 40, [_record("FAIL")])
    trend = get_trends([ID])[ID]
    assert trend["direction"] == "RIGHT" and trend["runs_recorded"] == 2  # not 1/1 from the newest run alone


def test_trend_flaky_pass_is_not_a_clean_pass(evidence_dir):
    from app.core.test_history import get_trends

    _run(evidence_dir, 1, "d" * 40, [_record("PASS", flaky=True)])
    assert get_trends([ID])[ID] is None  # no clean pass or fail on record: no arrow


@pytest.mark.parametrize("layer", ["playwright", "pytest", "vitest"])
def test_redacted_identity_is_never_read_as_a_file_so_change_is_unknown(evidence_dir, layer):
    redacted = f"{layer}::redacted-id-" + "a1" * 16
    _changes_file(evidence_dir, "a" * 40, "b" * 40, ["tests/ui/all_views_a11y.spec.ts", "README.md"])
    _run(evidence_dir, 1, "a" * 40, [_record("FAIL", test_id=redacted)])
    _run(evidence_dir, 2, "b" * 40, [_record("PASS", test_id=redacted)])
    explanation = get_test_history(redacted, limit=10)["items"][0]["explanation"]
    assert explanation["test_file_changed"] is None
    assert "not recorded" in explanation["likely_cause"]


def test_playwright_spec_name_still_matches_a_changed_spec(evidence_dir):
    spec_id = "playwright::all_views_a11y.spec.ts:10::A11Y-1: views"
    _changes_file(evidence_dir, "a" * 40, "b" * 40, ["tests/ui/accessibility/all_views_a11y.spec.ts"])
    _run(evidence_dir, 1, "a" * 40, [_record("FAIL", test_id=spec_id)])
    _run(evidence_dir, 2, "b" * 40, [_record("PASS", test_id=spec_id)])
    assert get_test_history(spec_id, limit=10)["items"][0]["explanation"]["test_file_changed"] is True
