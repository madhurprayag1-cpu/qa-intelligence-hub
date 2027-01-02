from urllib.parse import quote

import pytest
from fastapi.testclient import TestClient

from app.core import evidence_explorer


def test_auth_demo_session_endpoint(client: TestClient):
    response = client.post("/auth/demo-session")
    assert response.status_code == 200
    data = response.json()
    assert "access_token" in data
    assert data["token_type"] == "bearer"
    assert data["user"]["email"] == "passenger@qahub.io"
    assert data["user"]["role"] == "passenger"


def test_list_capabilities_endpoint(client: TestClient):
    response = client.get("/qa/capabilities?limit=10")
    assert response.status_code == 200
    data = response.json()
    assert "capabilities" in data
    assert data["total"] > 0
    assert len(data["capabilities"]) <= 10
    cap = data["capabilities"][0]
    assert "id" in cap
    assert "domain" in cap
    assert "feature" in cap


def test_get_single_capability_details(client: TestClient):
    # Lookup list to get first ID
    list_resp = client.get("/qa/capabilities?limit=1")
    cap_id = list_resp.json()["capabilities"][0]["id"]

    response = client.get(f"/qa/capabilities/{cap_id}")
    assert response.status_code == 200
    data = response.json()
    assert "capability" in data
    assert data["capability"]["id"] == cap_id
    assert "latest_execution" in data


def test_list_tests_endpoint_with_status_filtering(client: TestClient):
    # ALL tests
    all_resp = client.get("/qa/tests?limit=20")
    assert all_resp.status_code == 200
    all_data = all_resp.json()
    assert "tests" in all_data
    assert all_data["total"] > 0
    assert "passed_count" in all_data
    freshness = all_data.get("evidence_freshness")
    assert isinstance(freshness, dict)
    assert freshness.get("status") in {"CURRENT_REVISION", "RECENT_REVISION", "HISTORICAL_REVISION", "UNKNOWN"}
    assert freshness.get("source") in {"published_for_revision", "stored"}
    assert "snapshot_commit_sha" in freshness
    assert "serving_commit_sha" in freshness
    assert freshness.get("message")

    # PASSED tests only
    passed_resp = client.get("/qa/tests?status=PASSED&limit=20")
    assert passed_resp.status_code == 200
    passed_data = passed_resp.json()
    for t in passed_data["tests"]:
        assert t["status"] == "PASS"

    # Search filter
    search_resp = client.get("/qa/tests?search=airlines&limit=10")
    assert search_resp.status_code == 200
    for t in search_resp.json()["tests"]:
        assert (
            "airline" in t["test_id"].lower() or "airline" in t["test_name"].lower() or "airline" in t["domain"].lower()
        )


def test_get_individual_test_details_are_the_stored_record(client: TestClient):
    """Every value of a detail answer is stored in the snapshot, or is a plan text of the catalog."""
    run_id, records = evidence_explorer.get_run_records()
    # Vitest records of a real CI run are not in the pytest/Playwright catalog, so the
    # catalog-based comparison below uses the first and last record that has an entry.
    cataloged = [r for r in records if evidence_explorer.get_capability_for_test(r["test_id"])]
    for rec in (cataloged[0], cataloged[-1]):
        resp = client.get(f"/qa/tests/{quote(rec['test_id'], safe='')}")
        assert resp.status_code == 200
        detail = resp.json()
        cap = evidence_explorer.get_capability_for_test(rec["test_id"])
        assert detail["run_id"] == run_id
        for field, stored in {
            "test_id": "test_id",
            "test_name": "feature",
            "feature": "feature",
            "status": "status",
            "duration_sec": "duration",
            "timestamp": "timestamp",
            "environment": "environment",
            "commit_sha": "commit_sha",
            "expected_result": "expected",
            "actual_result": "actual",
            "defect_association": "defect_id",
            "failure_reason": "failure_reason",
            "evidence_artifact": "evidence",
        }.items():
            assert detail[field] == rec[stored], field
        assert (detail["domain"], detail["layer"]) == (rec["domain"].upper(), rec["layer"].upper())
        assert (detail["capability_id"], detail["priority"]) == (cap["id"], cap["priority"])
        assert detail["preconditions"] == cap["preconditions"]
        assert detail["duration_recorded"] is True

        # The snapshot holds none of these, so the answer says "not recorded".
        assert detail["assertions"] == []
        assert detail["sensitive_data_masked"] is False
        assert detail["execution_id"] == ""
        for field in ("http_method", "endpoint", "response_status", "response_validation"):
            assert detail[field] is None, field


def test_a_stored_record_without_a_catalog_entry_still_answers_with_its_stored_values(client: TestClient):
    """A Vitest case of a real CI run has no plan text: the answer keeps the stored facts and leaves plan fields empty."""
    run_id, records = evidence_explorer.get_run_records()
    uncataloged = [r for r in records if evidence_explorer.get_capability_for_test(r["test_id"]) is None]
    assert uncataloged, "the stored run is expected to hold records the catalog does not list"
    for rec in (uncataloged[0], uncataloged[-1]):
        resp = client.get(f"/qa/tests/{quote(rec['test_id'], safe='')}")
        assert resp.status_code == 200
        detail = resp.json()
        assert detail["run_id"] == run_id
        assert detail["test_id"] == rec["test_id"]
        assert detail["status"] == rec["status"]
        assert detail["priority"] is None
        assert detail["preconditions"] is None


def test_test_without_a_record_in_the_chosen_run_is_not_found(client: TestClient):
    latest_id, latest = evidence_explorer.get_run_records()
    older_id = next(run["run_id"] for run in evidence_explorer.get_all_runs() if run["run_id"] != latest_id)
    older_tests = {rec["test_id"] for rec in evidence_explorer.get_run_records(older_id)[1]}
    test_id = next(
        rec["test_id"]
        for rec in latest
        if rec["test_id"] not in older_tests and evidence_explorer.get_capability_for_test(rec["test_id"])
    )
    cap_id = evidence_explorer.get_capability_for_test(test_id)["id"]
    for key in (test_id, cap_id):
        path = f"/qa/tests/{quote(key, safe='')}"
        assert client.get(path, params={"run_id": latest_id}).status_code == 200
        missing = client.get(path, params={"run_id": older_id})
        assert missing.status_code == 404
        assert "not found" in missing.json()["detail"]


def test_unknown_run_is_not_found_on_every_evidence_route(client: TestClient):
    test_id = evidence_explorer.get_run_records()[1][0]["test_id"]
    unknown = "RUN-DOES-NOT-EXIST-0000"
    for path, params in (
        ("/qa/tests", {"run_id": unknown}),
        (f"/qa/tests/{quote(test_id, safe='')}", {"run_id": unknown}),
        (f"/qa/runs/{unknown}", {}),
        (f"/qa/runs/{unknown}/tests", {}),
    ):
        response = client.get(path, params=params)
        assert response.status_code == 404, path
        assert unknown in response.json()["detail"], path


def test_capability_without_a_record_has_no_latest_execution(client: TestClient, monkeypatch):
    cap_id = client.get("/qa/capabilities?limit=1").json()["capabilities"][0]["id"]
    assert client.get(f"/qa/capabilities/{cap_id}").json()["latest_execution"]["capability_id"] == cap_id
    monkeypatch.setattr(evidence_explorer, "get_run_records", lambda run_id=None: ("RUN-EMPTY", []))
    assert client.get(f"/qa/capabilities/{cap_id}").json()["latest_execution"] is None


def test_stored_checks_are_returned_as_recorded(client: TestClient, monkeypatch):
    """A record that holds per-check details gets them back unchanged through the typed answer."""
    checks = [
        {"assertion_index": 1, "name": "status code", "expected": "200", "actual": "500", "status": "FAIL"},
        {"assertion_index": 2, "name": "body is JSON", "expected": "yes", "actual": "yes", "status": "PASS"},
    ]
    record = {"test_id": "pytest::tests.sample::test_stored", "status": "FAIL", "assertions": checks}
    monkeypatch.setattr(evidence_explorer, "get_run_records", lambda run_id=None: ("RUN-SAMPLE", [record]))
    response = client.get(f"/qa/tests/{quote(record['test_id'], safe='')}")
    assert response.status_code == 200
    assert response.json()["assertions"] == checks


@pytest.mark.parametrize(
    "stored, recorded, seconds, milliseconds",
    [
        ({"duration": 1.25}, True, 1.25, 1250),
        ({"duration": 0}, True, 0, 0),
        ({"duration": None}, False, 0, 0),
        ({}, False, 0, 0),
    ],
    ids=["stored", "stored as zero", "stored as null", "not stored"],
)
def test_detail_says_whether_a_duration_was_recorded(
    client: TestClient, monkeypatch, stored, recorded, seconds, milliseconds
):
    """A test that took 0 s and a test without a stored duration both answer 0; the flag tells them apart."""
    record = {"test_id": "pytest::tests.sample::test_stored", "status": "PASS", **stored}
    monkeypatch.setattr(evidence_explorer, "get_run_records", lambda run_id=None: ("RUN-SAMPLE", [record]))
    detail = client.get(f"/qa/tests/{quote(record['test_id'], safe='')}").json()
    assert detail["duration_recorded"] is recorded
    assert (detail["duration_sec"], detail["duration_ms"]) == (seconds, milliseconds)


def test_list_runs_and_run_detail(client: TestClient):
    # List runs
    runs_resp = client.get("/qa/runs")
    assert runs_resp.status_code == 200
    runs_data = runs_resp.json()
    assert "runs" in runs_data
    assert runs_data["total"] > 0

    first_run = runs_data["runs"][0]
    run_id = first_run["run_id"]
    assert "transaction_id" in first_run
    assert "execution_id" in first_run
    assert "pass_rate" in first_run
    assert "domains" in first_run

    # Drill down into specific run
    detail_resp = client.get(f"/qa/runs/{run_id}")
    assert detail_resp.status_code == 200
    detail = detail_resp.json()
    assert detail["run_id"] == run_id
    assert "domains" in detail
    # Snapshots hold no gate decision, branch, transaction or execution id.
    assert detail["quality_gate"] == {"policy": "", "passed": False, "status": "NOT_RECORDED", "audit_mode": ""}
    assert detail["quality_gate_result"] == "NOT_RECORDED"
    assert detail["evidence_status"] == "RECORDED"
    for field in ("transaction_id", "execution_id", "branch", "start_time", "end_time"):
        assert detail[field] == "", field

    # Domain distribution has all 5 domains + platform
    for dom in ["airline", "healthcare", "fintech", "ecommerce", "telecom"]:
        assert dom in detail["domains"]
        assert "total" in detail["domains"][dom]
        assert "passed" in detail["domains"][dom]

    # Drill down into tests for specific run
    run_tests_resp = client.get(f"/qa/runs/{run_id}/tests?limit=10")
    assert run_tests_resp.status_code == 200
    assert len(run_tests_resp.json()["tests"]) <= 10


def test_negative_cases_and_error_handling(client: TestClient):
    # 1. Non-existent capability ID -> 404
    bad_cap = client.get("/qa/capabilities/NON_EXISTENT_CAP_99999")
    assert bad_cap.status_code == 404
    assert "not found" in bad_cap.json()["detail"].lower()

    # 2. Non-existent test ID -> 404
    bad_test = client.get("/qa/tests/tests/non_existent_file.py::test_missing")
    assert bad_test.status_code == 404
    assert "not found" in bad_test.json()["detail"].lower()

    # 3. Non-existent run ID -> 404
    bad_run = client.get("/qa/runs/RUN-DOES-NOT-EXIST-0000")
    assert bad_run.status_code == 404
    assert "not found" in bad_run.json()["detail"].lower()

    # 4. Unauthenticated booking creation rejected -> 401 Missing Authorization Bearer token
    unauth_booking = client.post(
        "/bookings",
        json={"flight_id": 1, "passenger_name": "Attacker", "passenger_email": "attacker@evil.com", "seats": 1},
    )
    assert unauth_booking.status_code == 401
    assert "Missing Authorization Bearer token" in unauth_booking.json()["detail"]

    # 5. Invalid bearer token format rejected -> 401
    bad_token = client.post(
        "/bookings",
        headers={"Authorization": "Bearer not-a-valid-jwt-token"},
        json={"flight_id": 1, "passenger_name": "Attacker", "passenger_email": "attacker@evil.com", "seats": 1},
    )
    assert bad_token.status_code == 401


def test_serving_revision_verification_endpoint(client: TestClient):
    response = client.get("/qa/release/serving-revision")
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "ok"
    assert "application_version" in data
    assert "environment" in data
    assert "serving_sha" in data
    assert "vercel_environment" in data
    assert "vercel_url" in data
    assert "vercel_region" in data
