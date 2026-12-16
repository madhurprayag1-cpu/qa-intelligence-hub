"""Unit tests for qa-engine/branch_cleanup.py (delete branches already in main)."""

import json
import subprocess

import branch_cleanup as bc
import pytest
from qa_alert import GitHubClient, HttpResponse

TOKEN = "ghs_synthetic_token_value_123"
ENV = {"GITHUB_TOKEN": TOKEN, "GITHUB_REPOSITORY": "acme/hub"}
NOW = 1_800_000_000.0
DAY = bc.SECONDS_PER_DAY
MAIN_TREE = "t" * 40


def facts(name="feature/x", protected=False, open_pr=False, age=10.0, merged=True):
    return bc.BranchFacts(name, protected, open_pr, age, merged)


@pytest.mark.parametrize(
    "branch_facts, expected_reason",
    [
        (facts(name="main"), "default branch"),
        (facts(protected=True), "protected"),
        (facts(name="release/1"), "matches a keep pattern"),
        (facts(open_pr=True), "has an open pull request"),
        (facts(age=1.0), "younger than 3 days"),
        (facts(age=None), "younger than 3 days"),
        (facts(merged=False), "has changes not in the default branch"),
        (facts(merged=None), "has changes not in the default branch"),
    ],
)
def test_decide_keeps_every_unsafe_or_unsure_branch(branch_facts, expected_reason):
    assert bc.decide(branch_facts, "main", 3, ["release/*"]) == (bc.KEEP, expected_reason)


def test_decide_deletes_old_fully_merged_branch_without_open_pr():
    assert bc.decide(facts(age=3.0), "main", 3, []) == (bc.DELETE, "fully merged into main")


def test_decide_open_pr_wins_over_merged_dependabot_branch():
    dependabot = facts(name="dependabot/pip/x-1.2", open_pr=True, merged=True)
    assert bc.decide(dependabot, "main", 0, [])[0] == bc.KEEP


class FakeGit:
    """Scripted git: tip ages per branch and merge-tree results."""

    def __init__(self, ages_days, merge_trees):
        self.ages_days = ages_days
        self.merge_trees = merge_trees  # branch -> (returncode, tree)
        self.calls = []

    def __call__(self, args):
        self.calls.append(args)
        ok = subprocess.CompletedProcess(args, 0, "", "")
        if args[0] == "fetch":
            return ok
        if args[0] == "log":
            branch = args[-1].removeprefix("refs/remotes/origin/")
            ok.stdout = str(int(NOW - self.ages_days[branch] * DAY))
            return ok
        if args[0] == "rev-parse" and args[1] == "--verify":
            known = args[-1].removeprefix("refs/remotes/origin/") in self.ages_days
            return subprocess.CompletedProcess(args, 0 if known else 1, "", "")
        if args[0] == "rev-parse":
            ok.stdout = MAIN_TREE
            return ok
        if args[0] == "merge-tree":
            code, tree = self.merge_trees[args[-1].removeprefix("refs/remotes/origin/")]
            return subprocess.CompletedProcess(args, code, f"{tree}\nmore\n", "conflict" if code else "")
        raise AssertionError(args)


class FakeApi:
    def __init__(self, branches, open_prs, delete_status=204):
        self.branches = branches
        self.open_prs = open_prs
        self.delete_status = delete_status
        self.deleted = []

    def __call__(self, method, url, headers, body):
        assert headers["Authorization"] == f"Bearer {TOKEN}"
        path = url.removeprefix("https://api.github.com/repos/acme/hub")
        if method == "DELETE":
            self.deleted.append(path.removeprefix("/git/refs/heads/"))
            return HttpResponse(self.delete_status, b"")
        if path == "":
            return _json({"default_branch": "main"})
        if path.startswith("/branches"):
            return _json(self.branches if "page=1" in path else [])
        if path.startswith("/pulls"):
            return _json(self.open_prs if "page=1" in path else [])
        raise AssertionError(path)


def _json(payload):
    return HttpResponse(200, json.dumps(payload).encode())


def _pr(ref, repo="acme/hub"):
    return {"head": {"ref": ref, "repo": {"full_name": repo}}}


def _options(**overrides):
    values = {
        "repository": "acme/hub",
        "token": TOKEN,
        "api_url": "https://api.github.com",
        "min_age_days": 3.0,
        "keep_patterns": [],
        "only_branch": None,
        "dry_run": False,
    }
    values.update(overrides)
    return bc.Options(**values)


@pytest.fixture
def scenario():
    branches = [
        {"name": "main", "protected": True},
        {"name": "fix/squashed", "protected": False},
        {"name": "feature/wip", "protected": False},
        {"name": "feature/conflict", "protected": False},
        {"name": "test/new", "protected": False},
        {"name": "dependabot/npm/x", "protected": False},
        {"name": "fork-name-clash", "protected": False},
    ]
    ages = {
        "main": 0,
        "fix/squashed": 5,
        "feature/wip": 9,
        "feature/conflict": 9,
        "test/new": 0.5,
        "dependabot/npm/x": 9,
        "fork-name-clash": 9,
    }
    trees = {
        "fix/squashed": (0, MAIN_TREE),
        "feature/wip": (0, "w" * 40),
        "feature/conflict": (1, "c" * 40),
        "test/new": (0, MAIN_TREE),
        "dependabot/npm/x": (0, MAIN_TREE),
        "fork-name-clash": (0, MAIN_TREE),
    }
    # An open PR from a fork with the same branch name must not protect our branch.
    api = FakeApi(branches, [_pr("dependabot/npm/x"), _pr("fork-name-clash", "evil/fork")])
    return api, FakeGit(ages, trees)


def _run(api, git, **overrides):
    client = GitHubClient(api, "https://api.github.com", "acme/hub", TOKEN)
    rows = bc.sweep(_options(**overrides), client, bc.GitRepo(git), NOW)
    return {name: (action, reason) for name, action, reason in rows}


def test_sweep_deletes_only_old_fully_merged_branches(scenario):
    api, git = scenario
    result = _run(api, git)
    assert sorted(api.deleted) == ["fix/squashed", "fork-name-clash"]
    assert result["fix/squashed"] == (bc.DELETE, "fully merged into main; deleted")
    assert result["main"][0] == bc.KEEP
    assert result["feature/wip"] == (bc.KEEP, "has changes not in the default branch")
    assert result["feature/conflict"] == (bc.KEEP, "has changes not in the default branch")
    assert result["test/new"] == (bc.KEEP, "younger than 3 days")
    assert result["dependabot/npm/x"] == (bc.KEEP, "has an open pull request")


def test_sweep_skips_merge_check_when_an_earlier_rule_keeps_the_branch(scenario):
    api, git = scenario
    _run(api, git)
    merge_checked = {c[-1].removeprefix("refs/remotes/origin/") for c in git.calls if c[0] == "merge-tree"}
    assert merge_checked == {"fix/squashed", "feature/wip", "feature/conflict", "fork-name-clash"}


def test_dry_run_deletes_nothing(scenario):
    api, git = scenario
    result = _run(api, git, dry_run=True)
    assert api.deleted == []
    assert result["fix/squashed"] == (bc.DELETE, "fully merged into main; dry run")


def test_single_branch_mode_after_pr_merge(scenario):
    api, git = scenario
    result = _run(api, git, only_branch="test/new", min_age_days=0)
    assert result == {"test/new": (bc.DELETE, "fully merged into main; deleted")}
    assert api.deleted == ["test/new"]


def test_already_deleted_branch_is_not_an_error(scenario):
    api, git = scenario
    api.delete_status = 422
    result = _run(api, git, only_branch="fix/squashed")
    assert result["fix/squashed"] == (bc.DELETE, "fully merged into main; already gone")


def test_api_error_is_raised_and_redacted(scenario):
    api, git = scenario
    api.delete_status = 403
    with pytest.raises(bc.GitHubApiError) as exc:
        _run(api, git, only_branch="fix/squashed")
    assert "403" in str(exc.value) and TOKEN not in str(exc.value)


def test_git_failure_is_reported():
    def broken(args):
        return subprocess.CompletedProcess(args, 128, "", "fatal: bad object")

    with pytest.raises(bc.GitError, match="bad object"):
        bc.GitRepo(broken).fully_merged("x", "main")


def test_render_lists_every_branch():
    report = bc.render([("b", bc.DELETE, "fully merged into main; deleted"), ("a", bc.KEEP, "protected")], False)
    assert "deleted 1 of 2 branches" in report
    assert report.index("`a`") < report.index("`b`")


@pytest.mark.parametrize(
    "argv, env, message",
    [
        ([], {"GITHUB_TOKEN": TOKEN}, "GITHUB_REPOSITORY"),
        ([], {"GITHUB_REPOSITORY": "acme/hub"}, "GITHUB_TOKEN"),
        (["--min-age-days", "-1"], ENV, "min-age-days"),
        (["--branch", "bad branch;rm"], ENV, "--branch"),
    ],
)
def test_bad_input_exits_2(argv, env, message, capsys):
    assert bc.main(argv, env) == bc.EXIT_BAD_INPUT
    assert message in capsys.readouterr().err


def test_parse_options_defaults():
    opts = bc.parse_options(["--keep", "release/*"], ENV)
    assert (opts.min_age_days, opts.keep_patterns, opts.dry_run, opts.only_branch, opts.fetch) == (
        3.0,
        ["release/*"],
        False,
        None,
        True,
    )
    assert bc.parse_options(["--no-fetch"], ENV).fetch is False


def test_no_fetch_skips_git_fetch(scenario):
    api, git = scenario
    _run(api, git, fetch=False)
    assert not any(c[0] == "fetch" for c in git.calls)


def test_branch_missing_from_local_clone_is_kept(scenario):
    api, git = scenario
    del git.ages_days["fix/squashed"]
    result = _run(api, git, only_branch="fix/squashed")
    assert result["fix/squashed"][0] == bc.KEEP
    assert api.deleted == []
