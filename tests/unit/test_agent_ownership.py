"""Unit tests for qa-engine/agent_ownership.py and .agents/ownership.json (docs/MULTI_AGENT_RULES.md)."""

import json
import subprocess
from pathlib import Path

import pytest

import agent_ownership as ao

REPO_ROOT = Path(__file__).resolve().parents[2]
OWNERSHIP = ao.load_map()


def test_committed_map_is_valid():
    assert ao.validate(OWNERSHIP) == []


@pytest.mark.parametrize(
    ("path", "owner"),
    [
        ("backend/app/schemas/booking.py", "contract-owner"),
        (".qa/openapi-baseline.json", "generated"),
        ("frontend/src/generated/api-types.ts", "generated"),
        ("COVERAGE_MATRIX.md", "generated"),
        (".qa/quarantine.json", "shared"),
        ("requirements/registry.json", "shared"),
        ("tests/contract/test_openapi_baseline.py", "contract-owner"),
        ("backend/app/models/booking.py", "db-agent"),
        ("backend/migrations/versions/0001_init.py", "db-agent"),
        ("backend/app/core/ai_provider.py", "ai-agent"),
        ("backend/app/routers/flights.py", "backend-agent"),
        ("backend/requirements-dev.txt", "integrator"),
        ("frontend/src/App.tsx", "frontend-agent"),
        ("frontend/package.json", "integrator"),
        ("tests/ui/booking.spec.ts", "e2e-agent"),
        (".github/workflows/ci.yml", "devops-agent"),
        ("docs/GOVERNANCE.md", "docs-agent"),
        ("README.md", "integrator"),
        ("AGENTS.md", "integrator"),
        ("tests/unit/test_anything.py", "shared"),
        ("tests/catalog/master_catalog.json", "generated"),
        (".qa/openapi-breaking-allowlist.json", "human"),
        ("some/new/unmapped/file.txt", "integrator"),
    ],
)
def test_first_matching_rule_decides_owner(path, owner):
    assert ao.owner_of(path, OWNERSHIP) == owner


def test_single_star_stays_in_one_path_part():
    # "*.md" is for top-level guides only; nested Markdown falls through.
    assert ao.owner_of("frontend/README.md", OWNERSHIP) == "frontend-agent"


def test_worker_may_change_own_and_shared_files():
    files = ["backend/app/routers/flights.py", "tests/api/test_flights.py", "tests/unit/test_x.py"]
    assert ao.violations("backend-agent", files, OWNERSHIP) == []


def test_worker_may_not_change_another_agents_files():
    found = ao.violations("backend-agent", ["frontend/src/App.tsx", "backend/app/schemas/x.py"], OWNERSHIP)
    assert len(found) == 2
    assert "owned by 'frontend-agent'" in found[0]
    assert "owned by 'contract-owner'" in found[1]


def test_worker_may_commit_regenerated_files_for_its_change():
    files = ["backend/app/routers/flights.py", ".qa/openapi-baseline.json", "tests/catalog/master_catalog.json"]
    assert ao.violations("backend-agent", files, OWNERSHIP) == []


def test_orchestrator_edits_only_its_board():
    assert ao.violations("orchestrator", [".agents/TASKS.md", ".agents/PROGRESS.md"], OWNERSHIP) == []
    assert ao.violations("orchestrator", ["tests/unit/test_x.py"], OWNERSHIP)
    assert ao.violations("orchestrator", ["tests/catalog/master_catalog.json"], OWNERSHIP)


def test_worker_may_not_change_integrator_files():
    assert ao.violations("frontend-agent", ["frontend/package-lock.json"], OWNERSHIP)


def test_integrator_may_change_anything_but_human_files():
    assert ao.violations("integrator", ["frontend/src/App.tsx", "AGENTS.md"], OWNERSHIP) == []
    assert ao.violations("integrator", [".qa/openapi-breaking-allowlist.json"], OWNERSHIP)


def test_verifier_changes_nothing():
    assert ao.violations("verifier", ["tests/unit/test_x.py"], OWNERSHIP)


def test_unknown_agent_is_rejected():
    assert ao.violations("rogue-agent", ["README.md"], OWNERSHIP) == [
        "unknown agent 'rogue-agent' (not in .agents/ownership.json)"
    ]


def test_validate_catches_bad_maps():
    bad = json.loads(json.dumps(OWNERSHIP))
    bad["rules"].append({"path": "x", "owner": "nobody"})
    bad["rules"].insert(0, {"path": "y", "owner": "verifier"})
    errors = ao.validate(bad)
    assert any("unknown owner 'nobody'" in e for e in errors)
    assert any("verifier must not own files" in e for e in errors)
    assert any("catch-all" in e for e in errors)


@pytest.mark.parametrize(
    ("branch", "agent"),
    [
        ("agent/backend-agent/T07", "backend-agent"),
        ("agent/e2e-agent/T7.1", "e2e-agent"),
        ("feat/new-filter", None),
        ("agent/backend-agent", None),
    ],
)
def test_agent_from_branch(branch, agent):
    assert ao.agent_from_branch(branch) == agent


def test_cli_passes_non_agent_branch():
    assert ao.main(["--branch", "feat/x", "--files", "frontend/src/App.tsx"]) == 0


def test_cli_fails_malformed_agent_branch():
    assert ao.main(["--branch", "agent/backend-agent", "--files", "README.md"]) == 1


def test_cli_reports_violation(capsys):
    assert ao.main(["--branch", "agent/frontend-agent/T3", "--files", "backend/app/main.py"]) == 1
    assert "owned by 'backend-agent'" in capsys.readouterr().out


def _fake_git(monkeypatch, stdout):
    calls = []

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, stdout=stdout, stderr="")

    monkeypatch.setattr(ao.subprocess, "run", fake_run)
    return calls


def test_cli_diff_mode_uses_merge_base_and_no_renames(monkeypatch):
    calls = _fake_git(monkeypatch, "frontend/src/App.tsx\0")
    assert ao.main(["--agent", "frontend-agent", "--base", "origin/main"]) == 0
    assert calls == [["git", "diff", "--name-only", "--no-renames", "-z", "origin/main...HEAD"]]


def test_cli_exact_base_diffs_two_dot(monkeypatch):
    calls = _fake_git(monkeypatch, "")
    assert ao.main(["--agent", "frontend-agent", "--base", "HEAD^1", "--exact-base"]) == 0
    assert calls[-1][-1] == "HEAD^1..HEAD"


def test_move_into_own_area_still_needs_the_source_path(monkeypatch):
    # With --no-renames, git lists both sides of `git mv backend/x.py frontend/x.py`.
    _fake_git(monkeypatch, "backend/x.py\0frontend/x.py\0")
    assert ao.main(["--agent", "frontend-agent", "--base", "origin/main"]) == 1


def test_nul_separated_names_keep_unusual_paths(monkeypatch):
    _fake_git(monkeypatch, "frontend/caf\u00e9 menu.ts\0")
    assert ao.changed_files("origin/main") == ["frontend/caf\u00e9 menu.ts"]


def test_map_ref_reads_map_from_git(monkeypatch):
    calls = _fake_git(monkeypatch, json.dumps(OWNERSHIP))
    assert ao.load_map(ref="HEAD^1") == OWNERSHIP
    assert calls == [["git", "show", "HEAD^1:.agents/ownership.json"]]


def test_non_agent_branch_passes_without_loading_map(monkeypatch):
    calls = _fake_git(monkeypatch, "")
    assert ao.main(["--branch", "feat/x", "--base", "HEAD^1", "--map-ref", "HEAD^1"]) == 0
    assert calls == []


def test_missing_map_at_ref_fails_agent_branch(monkeypatch):
    def fail(cmd, **kwargs):
        raise subprocess.CalledProcessError(128, cmd)

    monkeypatch.setattr(ao.subprocess, "run", fail)
    assert ao.main(["--branch", "agent/backend-agent/T1", "--base", "HEAD^1", "--map-ref", "HEAD^1"]) == 1


def test_every_role_but_orchestrator_has_a_subagent_definition():
    defined = {p.stem for p in (REPO_ROOT / ".claude" / "agents").glob("*.md")}
    expected = set(OWNERSHIP["agents"]) - {"orchestrator"}
    assert defined == expected


def test_ci_runs_the_ownership_check_on_pull_requests():
    ci = (REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert "python qa-engine/agent_ownership.py --validate" in ci
    assert "startsWith(github.head_ref, 'agent/')" in ci
    assert "github.event_name == 'pull_request'" in ci
    assert "git show 'HEAD^1:qa-engine/agent_ownership.py' > " + '"$checker"' in ci
    assert 'python -I "$checker" --branch "$HEAD_REF" --base HEAD^1 --exact-base --map-ref HEAD^1' in ci
