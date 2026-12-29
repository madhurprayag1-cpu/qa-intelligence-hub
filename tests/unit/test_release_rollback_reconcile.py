"""Rollback reconciliation controls: no live credentials or network calls."""

import importlib.util
from pathlib import Path

import pytest

_SPEC = importlib.util.spec_from_file_location(
    "vercel_release", Path(__file__).resolve().parents[2] / "scripts/vercel_release.py"
)
release = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(release)

OLD, NEW, OTHER = "dpl_oldoldoldold", "dpl_newnewnewnew", "dpl_thirdthirdthird"
OLD_SHA, NEW_SHA, OTHER_SHA = "b" * 40, "a" * 40, "c" * 40
DOMAIN = "app.example.test"
ENV = {"VERCEL_TOKEN": "fake", "VERCEL_PROJECT_ID": "prj_x", "VERCEL_TEAM_ID": "team_x", "PRODUCTION_DOMAIN": DOMAIN}


def detail(deployment, sha, **changes):
    return {
        "id": deployment,
        "readyState": "READY",
        "target": "production",
        "projectId": "prj_x",
        "meta": {"githubCommitSha": sha},
        **changes,
    }


OLD_DETAIL = detail(OLD, OLD_SHA)
NEW_DETAIL = detail(NEW, NEW_SHA)


class FakeVercel:
    def __init__(self, alias=NEW_DETAIL, *, previous=None, alias_reads=None, post="ok", after=None):
        self.alias = alias
        self.previous = OLD_DETAIL if previous is None else previous
        self.alias_reads = list(alias_reads or [])
        self.post = post
        self.after = after
        self.writes = []
        self.calls = []

    def __call__(self, method, url, token):
        assert token == "fake"
        path = url.split("api.vercel.com", 1)[1].split("?")[0]
        self.calls.append((method, path))
        if method == "POST":
            self.writes.append(path)
            if self.after is not None:
                self.alias = self.after
            if self.post == "timeout":
                raise release.ReleaseError("Vercel API request failed: TimeoutError")
            return 201, None
        if path == "/v7/deployments":
            return 200, {"deployments": [{"uid": NEW, **NEW_DETAIL}]}
        if path == f"/v13/deployments/{DOMAIN}":
            return 200, self.alias_reads.pop(0) if self.alias_reads else self.alias
        assert path == f"/v13/deployments/{OLD}"
        return 200, self.previous


def rollback(fake, *extra):
    return release.main(
        [
            "rollback",
            "--to",
            OLD,
            "--expected-candidate",
            NEW,
            "--expected-previous-sha",
            OLD_SHA,
            "--expected-candidate-sha",
            NEW_SHA,
            *extra,
        ],
        call=fake,
        environ=ENV,
    )


def test_original_unsafe_rollback_without_candidate_is_rejected():
    fake = FakeVercel()
    assert release.main(["rollback", "--to", OLD], call=fake, environ=ENV) == 2
    assert fake.calls == []


def test_exact_candidate_restores_exact_previous_once(capsys):
    fake = FakeVercel()
    assert rollback(fake) == 0
    assert fake.writes == [f"/v10/projects/prj_x/promote/{OLD}"]
    assert "revision smoke must verify restoration" in capsys.readouterr().out


def test_previous_already_serving_is_noop(capsys):
    fake = FakeVercel(OLD_DETAIL)
    assert rollback(fake) == 0
    assert fake.writes == []
    assert "no mutation" in capsys.readouterr().out


@pytest.mark.parametrize("alias", [detail(OTHER, OTHER_SHA), detail(NEW, OTHER_SHA), detail(OLD, OTHER_SHA), {}])
def test_unknown_or_wrong_revision_alias_never_mutates(alias):
    fake = FakeVercel(alias)
    assert rollback(fake) == 2
    assert fake.writes == []


@pytest.mark.parametrize(
    "previous",
    [
        detail(OLD, OLD_SHA, readyState="ERROR"),
        detail(OLD, OLD_SHA, target="preview"),
        detail(OLD, OLD_SHA, projectId="prj_other"),
        detail(OTHER, OLD_SHA),
        detail(OLD, OTHER_SHA),
        {},
    ],
)
def test_not_eligible_previous_never_mutates(previous):
    fake = FakeVercel(previous=previous)
    assert rollback(fake) == 2
    assert fake.writes == []


def test_alias_movement_before_rollback_never_mutates():
    fake = FakeVercel(alias_reads=[NEW_DETAIL, detail(OTHER, OTHER_SHA)])
    assert rollback(fake) == 2
    assert fake.writes == []


@pytest.mark.parametrize("after,expected", [(OLD_DETAIL, 0), (NEW_DETAIL, 2), (detail(OTHER, OTHER_SHA), 2)])
def test_ambiguous_rollback_response_is_read_only_reconciled_once(after, expected):
    fake = FakeVercel(post="timeout", after=after)
    assert rollback(fake) == expected
    assert len(fake.writes) == 1


@pytest.mark.parametrize(
    "fake,expected",
    [
        (FakeVercel(OLD_DETAIL), 0),
        (FakeVercel(OLD_DETAIL, previous=detail(OLD, OLD_SHA, readyState="ERROR")), 2),
        (FakeVercel(OLD_DETAIL, alias_reads=[OLD_DETAIL, NEW_DETAIL]), 2),
    ],
)
def test_preflight_verifies_prior_eligibility_and_alias_identity(fake, expected):
    assert release.main(["preflight", "--sha", NEW_SHA, "--polls", "1"], call=fake, environ=ENV) == expected
    assert fake.writes == []
