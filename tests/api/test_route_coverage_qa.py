"""HTTP tests for QA router error paths (gap review S7: 400/404/422 untested).

Only requirement-trace and incident error paths are covered here. Routes whose
behaviour open PRs are changing (AI provider status / key preview) are left
alone.

Business rules pinned here:
- unknown requirements and incidents answer 404;
- an engineering plan whose payload ID differs from the path ID answers 400
  and leaves the stored requirement unchanged;
- resolving an incident needs a corrective action of at least 5 characters.
"""
import pytest
from tests.conftest import authenticated

UNKNOWN_REQ = "REQ-S7-UNKNOWN-0001"
UNKNOWN_INCIDENT = "INC-S7-UNKNOWN-0001"


@pytest.fixture(autouse=True)
def _qa_staff_session(client):
    """These routes need a QA staff bearer token off Vercel (roadmap P1-6)."""
    with authenticated(client, "qa@qahub.io"):
        yield


@pytest.mark.parametrize(
    "path",
    [f"/qa/requirements/{UNKNOWN_REQ}", f"/qa/requirements/{UNKNOWN_REQ}/test-plan"],
)
def test_unknown_requirement_reads_are_404(client, path):
    response = client.get(path)

    assert response.status_code == 404
    assert response.json()["detail"] == f"Requirement '{UNKNOWN_REQ}' not found"


def test_engineering_plan_for_unknown_requirement_is_404(client):
    response = client.post(
        f"/qa/requirements/{UNKNOWN_REQ}/engineering-plan", json={"requirement_id": UNKNOWN_REQ}
    )

    assert response.status_code == 404
    assert response.json()["detail"] == f"Requirement '{UNKNOWN_REQ}' not found"


def test_engineering_plan_with_mismatched_ids_is_400_and_changes_nothing(client):
    requirement_id = "REQ-S7-MISMATCH-001"
    analyzed = client.post(
        "/qa/requirements/analyze",
        json={
            "requirement_id": requirement_id,
            "requirement": "Reject engineering plans whose IDs disagree",
            "domain": "airline",
            "impacted_components": ["API"],
        },
    )
    assert analyzed.status_code == 200
    before = client.get(f"/qa/requirements/{requirement_id}").json()

    response = client.post(
        f"/qa/requirements/{requirement_id}/engineering-plan",
        json={"requirement_id": "REQ-S7-SOMETHING-ELSE"},
    )

    assert response.status_code == 400
    assert response.json()["detail"] == "Path and payload requirement IDs must match"
    after = client.get(f"/qa/requirements/{requirement_id}").json()
    assert after["status"] == before["status"]
    assert after["engineering_plan"] == before["engineering_plan"]


def test_engineering_plan_without_payload_id_is_422(client):
    response = client.post(f"/qa/requirements/{UNKNOWN_REQ}/engineering-plan", json={})

    assert response.status_code == 422
    assert ["body", "requirement_id"] in [error["loc"] for error in response.json()["detail"]]


def test_unknown_incident_read_is_404(client):
    response = client.get(f"/qa/production/incidents/{UNKNOWN_INCIDENT}")

    assert response.status_code == 404
    assert response.json()["detail"] == f"Incident '{UNKNOWN_INCIDENT}' not found"


def test_resolving_unknown_incident_is_404(client):
    response = client.post(
        f"/qa/production/incidents/{UNKNOWN_INCIDENT}/resolve",
        json={"corrective_action": "Roll back the faulty release."},
    )

    assert response.status_code == 404
    assert response.json()["detail"] == f"Incident '{UNKNOWN_INCIDENT}' not found"


def test_resolving_incident_with_short_corrective_action_is_422(client):
    response = client.post(
        f"/qa/production/incidents/{UNKNOWN_INCIDENT}/resolve", json={"corrective_action": "fix"}
    )

    assert response.status_code == 422
    assert ["body", "corrective_action"] in [error["loc"] for error in response.json()["detail"]]
