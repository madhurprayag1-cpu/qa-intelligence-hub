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
