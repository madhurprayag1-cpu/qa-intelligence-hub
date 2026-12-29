"""Use a fake Vercel API only; never contact production in this test."""

from tests.unit.test_release_production import DOMAIN, FakeVercel, NEW, OLD, OLD_SHA, SHA, TOKEN, _build, release


def test_mock_promotion_then_failed_smoke_restores_previous_alias(tmp_path):
    class StatefulFake(FakeVercel):
        def __init__(self):
            super().__init__([_build()])
            self.serving_id = OLD

        def __call__(self, method, url, token):
            if "/v13/deployments/" in url:
                requested = url.split("?")[0].rsplit("/", 1)[-1]
                selected = self.serving_id if requested == DOMAIN else requested
                revision = OLD_SHA if selected == OLD else SHA
                return 200, {
                    "id": selected,
                    "meta": {"githubCommitSha": revision},
                    "projectId": "prj_x",
                    "target": "production",
                    "readyState": "READY",
                }
            result = super().__call__(method, url, token)
            if method == "POST" and result[0] == 201:
                self.serving_id = url.split("?")[0].rsplit("/", 1)[-1]
            return result

    fake = StatefulFake()
    output = tmp_path / "release-output"
    env = {
        "VERCEL_TOKEN": TOKEN,
        "VERCEL_PROJECT_ID": "prj_x",
        "VERCEL_TEAM_ID": "team_x",
        "PRODUCTION_DOMAIN": DOMAIN,
        "GITHUB_OUTPUT": str(output),
    }

    def invoke(*args):
        return release.main(list(args), call=fake, environ=env, sleep=lambda _: None)

    assert invoke("preflight", "--sha", SHA) == 0
    assert fake.serving_id == OLD
    assert invoke("promote", "--sha", SHA, "--deployment", NEW, "--expected-previous", OLD) == 0
    assert fake.serving_id == NEW
    simulated_smoke_result = False
    if not simulated_smoke_result:
        assert (
            invoke(
                "rollback",
                "--to",
                OLD,
                "--expected-candidate",
                NEW,
                "--expected-previous-sha",
                OLD_SHA,
                "--expected-candidate-sha",
                SHA,
            )
            == 0
        )
    assert fake.serving_id == OLD
    assert fake.promoted == [NEW, OLD]


def test_mock_workflow_never_qualifies_as_real_staging():
    from pathlib import Path

    workflow = (Path(__file__).resolve().parents[2] / ".github/workflows/rehearse-release.yml").read_text()
    assert "backend/requirements-dev.txt" in workflow
    mock, staging = workflow.split("  staging-rehearsal:", 1)
    assert "name: Staging release rehearsal" not in mock
    assert "name: Staging release rehearsal" in staging
    assert "inputs.staging" in staging
    assert "exit 1" in staging
    assert "secrets." not in staging
