"""Guard boundary tests use fake config/metadata and never connect to Neon."""

import pytest

import stage_bootstrap as bootstrap


def valid_env():
    host = f"{bootstrap.ENDPOINT}.c-2.us-east-2.aws.neon.tech"
    return {
        "GITHUB_REPOSITORY": bootstrap.REPOSITORY,
        "GITHUB_REF": "refs/heads/main",
        "GITHUB_EVENT_NAME": "workflow_dispatch",
        "GITHUB_ACTOR": bootstrap.OWNER,
        "GITHUB_TRIGGERING_ACTOR": bootstrap.OWNER,
        "GITHUB_SHA": "a" * 40,
        "STAGE_BOOTSTRAP_ACK": bootstrap.ACK,
        "STAGING_RELEASE_ENABLED": "false",
        "STAGING_SYNTHETIC_ONLY": "false",
        "STAGING_NEON_PROJECT": bootstrap.PROJECT,
        "STAGING_NEON_BRANCH": bootstrap.BRANCH,
        "STAGING_NEON_ENDPOINT": bootstrap.ENDPOINT,
        "STAGING_NEON_HOST": host,
        "STAGING_NEON_MIGRATOR_ROLE": "stage_owner",
        "STAGING_NEON_DATABASE": "neondb",
        "STAGING_NEON_API_KEY": "synthetic-only",
        "STAGING_DATABASE_MIGRATOR_URL": f"postgresql://stage_owner:fake-password@{host}/neondb?sslmode=require",
    }


def test_stage_bootstrap_requires_owner_main_and_exact_stage_target(monkeypatch):
    env = valid_env()
    bootstrap.validate_dispatch(env)
    assert bootstrap.validate_target(env).host == env["STAGING_NEON_HOST"]
    monkeypatch.setattr(bootstrap, "verify_neon", lambda *_: pytest.fail("network must not run"))
    for variable, value in (
        ("GITHUB_REPOSITORY", "other/repo"),
        ("GITHUB_REF", "refs/heads/feature"),
        ("GITHUB_EVENT_NAME", "push"),
        ("GITHUB_ACTOR", "other"),
        ("GITHUB_TRIGGERING_ACTOR", "other"),
        ("GITHUB_SHA", "not-a-sha"),
        ("STAGE_BOOTSTRAP_ACK", "yes"),
        ("STAGING_RELEASE_ENABLED", "true"),
        ("STAGING_SYNTHETIC_ONLY", "true"),
        ("STAGING_NEON_PROJECT", "shy-mountain-97829207"),
        ("STAGING_NEON_BRANCH", "br-calm-sound-b5xdosu9"),
        ("STAGING_NEON_ENDPOINT", "ep-other"),
    ):
        with pytest.raises(bootstrap.BootstrapRefused):
            bootstrap.bootstrap({**env, variable: value})


def test_stage_bootstrap_rejects_unsafe_connection_url_without_logging_secret():
    env = valid_env()
    original = env["STAGING_DATABASE_MIGRATOR_URL"]
    for bad in (
        original.replace("sslmode=require", "sslmode=disable"),
        original + "&host=elsewhere.neon.tech",
        original + "&options=-csearch_path=other",
        original.replace(bootstrap.ENDPOINT, bootstrap.ENDPOINT + "-pooler"),
        original.replace("stage_owner", "other_role"),
        original.replace("/neondb?", "/otherdb?"),
        original.replace("postgresql://", "sqlite://"),
        original.replace(env["STAGING_NEON_HOST"], "unapproved.neon.tech"),
    ):
        with pytest.raises(bootstrap.BootstrapRefused) as exc:
            bootstrap.validate_target({**env, "STAGING_DATABASE_MIGRATOR_URL": bad})
        assert "fake-password" not in str(exc.value)


def test_stage_bootstrap_checks_live_neon_metadata_before_database():
    env = valid_env()
    replies = [
        {"branch": {"id": bootstrap.BRANCH, "parent_id": None}},
        {
            "endpoint": {
                "id": bootstrap.ENDPOINT,
                "branch_id": bootstrap.BRANCH,
                "project_id": bootstrap.PROJECT,
                "host": env["STAGING_NEON_HOST"],
                "type": "read_write",
            }
        },
        {"roles": [{"name": env["STAGING_NEON_MIGRATOR_ROLE"]}]},
        {"databases": [{"name": env["STAGING_NEON_DATABASE"]}]},
    ]

    def run(responses):
        queue = iter(responses)
        bootstrap.verify_neon(env, get=lambda path, key: next(queue))

    run(replies)
    for index, replacement in (
        (0, {"branch": {"id": bootstrap.BRANCH, "parent_id": "br-other"}}),
        (1, {"endpoint": {"id": bootstrap.ENDPOINT, "branch_id": "br-other"}}),
        (2, {"roles": []}),
        (3, {"databases": []}),
    ):
        modified = list(replies)
        modified[index] = replacement
        with pytest.raises(bootstrap.BootstrapRefused):
            run(modified)


def test_stage_bootstrap_nonempty_database_stops_before_migration(monkeypatch):
    env = valid_env()
    monkeypatch.setattr(bootstrap, "verify_neon", lambda _: None)
    monkeypatch.delenv("DATABASE_URL", raising=False)

    class Engine:
        def dispose(self):
            pass

    monkeypatch.setattr(bootstrap, "create_engine", lambda *args, **kwargs: Engine())

    def blocked(engine, url):
        raise bootstrap.BootstrapRefused("already initialized")

    monkeypatch.setattr(bootstrap, "verify_empty", blocked)
    with pytest.raises(bootstrap.BootstrapRefused, match="already initialized"):
        bootstrap.bootstrap(env)
    import os

    assert "DATABASE_URL" not in os.environ
