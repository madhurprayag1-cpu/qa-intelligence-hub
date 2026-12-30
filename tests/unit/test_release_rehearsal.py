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
    assert "environment: staging-release" in staging
    assert "STAGING_RELEASE_ENABLED" in staging
    assert "STAGING_SYNTHETIC_ONLY" in staging
    assert "secrets.VERCEL_TOKEN" not in staging
    assert "secrets.PRODUCTION_DATABASE_URL" not in staging
    assert "secrets.STAGING_VERCEL_TOKEN" in staging
    assert "secrets.STAGING_NEON_API_KEY" in staging
    assert "127.0.0.1:5432/qa_rehearsal" in staging

    from scripts.check_sha_green import STAGING_REQUIRED_STEPS

    for name in STAGING_REQUIRED_STEPS:
        assert staging.count(f"name: {name}") == 1
    assert 'test "$code" = 1' in staging
    assert '["deployed-revision"]' in staging
    assert "--expected-candidate-sha" in staging
    assert "steps.deploy.outcome != 'skipped'" in staging
    assert "continue-on-error" not in staging


def test_staging_guard_rejects_production_before_any_network(monkeypatch, tmp_path):
    import urllib.request
    from pathlib import Path

    import pytest

    workflow = (Path(__file__).resolve().parents[2] / ".github/workflows/rehearse-release.yml").read_text()
    guard = workflow.split("name: Validate distinct staging target", 1)[1].split("python3 -I -S - <<'PY'\n", 1)[1]
    source = "\n".join(line[10:] for line in guard.split("\n          PY", 1)[0].splitlines())
    values = {
        "VERCEL_PROJECT_ID": "prj_J9xBHnZBXK0G7SHYXQXpL0OAGDWP",
        "VERCEL_TEAM_ID": "team_1234567890",
        "STAGING_DOMAIN": "qa-intelligence-hub-staging-test.vercel.app",
        "STAGING_NEON_PROJECT": "synthetic-test",
        "STAGING_NEON_BRANCH": "br-test",
        "STAGING_NEON_ENDPOINT": "ep-test",
        "STAGING_NEON_HOST": "ep-test.neon.tech",
        "VERCEL_TOKEN": "fake",
        "NEON_KEY": "fake",
        "RUNNER_TEMP": str(tmp_path),
    }
    for key, value in values.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setattr(urllib.request, "build_opener", lambda *args: pytest.fail("network must not run"))
    synthetic_project = "prj_" + "0" * 10
    for key, forbidden in (
        ("VERCEL_PROJECT_ID", values["VERCEL_PROJECT_ID"]),
        ("STAGING_DOMAIN", "qa-intelligence-hub-flax.vercel.app"),
        ("STAGING_NEON_PROJECT", "shy-mountain-97829207"),
        ("STAGING_NEON_BRANCH", "br-calm-sound-b5xdosu9"),
        ("NEON_KEY", ""),
    ):
        monkeypatch.setenv("VERCEL_PROJECT_ID", synthetic_project)
        monkeypatch.setenv(key, forbidden)
        with pytest.raises(SystemExit, match="Missing or non-isolated"):
            exec(compile(source, "<staging-guard>", "exec"), {"__name__": "__test__"})
        monkeypatch.setenv(key, synthetic_project if key == "VERCEL_PROJECT_ID" else values[key])
    assert not (tmp_path / "staging-smoke-config.json").exists()


def test_staging_guard_checks_live_metadata_and_exclusive_domain(monkeypatch, tmp_path):
    import json
    import urllib.request
    from pathlib import Path

    import pytest

    workflow = (Path(__file__).resolve().parents[2] / ".github/workflows/rehearse-release.yml").read_text()
    guard = workflow.split("name: Validate distinct staging target", 1)[1].split("python3 -I -S - <<'PY'\n", 1)[1]
    source = "\n".join(line[10:] for line in guard.split("\n          PY", 1)[0].splitlines())
    values = {
        "VERCEL_PROJECT_ID": "prj_1234567890",
        "VERCEL_TEAM_ID": "team_1234567890",
        "STAGING_DOMAIN": "qa-intelligence-hub-staging-test.vercel.app",
        "STAGING_NEON_PROJECT": "synthetic-test",
        "STAGING_NEON_BRANCH": "br-test",
        "STAGING_NEON_ENDPOINT": "ep-test",
        "STAGING_NEON_HOST": "ep-test.neon.tech",
        "VERCEL_TOKEN": "mock",
        "NEON_KEY": "mock",
        "RUNNER_TEMP": str(tmp_path),
    }
    for key, value in values.items():
        monkeypatch.setenv(key, value)

    project, domain = values["VERCEL_PROJECT_ID"], values["STAGING_DOMAIN"]
    responses = [
        {"id": project},
        {"name": domain, "verified": True},
        {"domains": [{"name": domain}], "pagination": {"next": None}},
        {"branch": {"id": values["STAGING_NEON_BRANCH"]}},
        {
            "endpoint": {
                "id": values["STAGING_NEON_ENDPOINT"],
                "branch_id": values["STAGING_NEON_BRANCH"],
                "project_id": values["STAGING_NEON_PROJECT"],
                "host": values["STAGING_NEON_HOST"],
            }
        },
    ]

    def run(replies):
        import io

        queue = iter(replies)

        class Opener:
            def open(self, req, timeout):
                assert req.full_url.startswith(("https://api.vercel.com/", "https://console.neon.tech/"))
                assert timeout == 20
                return io.BytesIO(json.dumps(next(queue)).encode())

        monkeypatch.setattr(urllib.request, "build_opener", lambda *args: Opener())
        exec(compile(source, "<staging-guard>", "exec"), {"__name__": "__test__"})

    for index, replacement, error in (
        (1, {"name": domain, "verified": False}, "exclusive alias"),
        (2, {"domains": [{"name": domain}, {"name": "qa-intelligence-hub-flax.vercel.app"}]}, "exclusive alias"),
        (4, {"endpoint": {"id": "ep-test", "branch_id": "br-other"}}, "endpoint binding"),
    ):
        replies = list(responses)
        replies[index] = replacement
        with pytest.raises(SystemExit, match=error):
            run(replies)
        assert not (tmp_path / "staging-smoke-config.json").exists()

    run(responses)
    config = json.loads((tmp_path / "staging-smoke-config.json").read_text())
    import re

    assert config["allowed_host_patterns"] == [re.escape(domain)]
    assert not re.fullmatch(config["allowed_host_patterns"][0], "qa-intelligence-hub-flax.vercel.app")
