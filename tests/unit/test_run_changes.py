"""run_changes.py records real git ranges between retained runs and nothing else."""

import json
import subprocess

import run_changes


def _git(repo, *args):
    env = {
        "GIT_AUTHOR_NAME": "t",
        "GIT_AUTHOR_EMAIL": "t@example.test",
        "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@example.test",
        "PATH": "/usr/bin:/bin:/usr/local/bin",
    }
    return subprocess.run(["git", *args], cwd=repo, env=env, check=True, capture_output=True, text=True).stdout.strip()


def _commit(repo, name, subject):
    (repo / name).write_text(subject, encoding="utf-8")
    _git(repo, "add", name)
    _git(repo, "commit", "-q", "-m", subject)
    return _git(repo, "rev-parse", "HEAD")


def _retain(repo, folder, run_no, sha):
    directory = repo / ".qa" / folder
    directory.mkdir(parents=True, exist_ok=True)
    (directory / f"RUN-CI-{run_no}-{sha[:8].upper()}.json.gz.b64").write_text("x", encoding="utf-8")


def test_pairs_hold_real_commits_pr_numbers_and_files(tmp_path, monkeypatch):
    _git(tmp_path, "init", "-q")
    first = _commit(tmp_path, "a.txt", "init")
    _commit(tmp_path, "b.txt", "feat: add b (#12)")
    third = _commit(tmp_path, "tests_x.py", "fix: change test\x01 (#13)")
    _retain(tmp_path, "evidence", 100, first)
    _retain(tmp_path, "test-history", 200, third)
    (tmp_path / ".qa" / "evidence" / "RUN-CI-300-DEADBEEF.json.gz.b64").write_text("x", encoding="utf-8")
    monkeypatch.setattr(run_changes, "ROOT", tmp_path)
    data = run_changes.build()
    assert list(data["pairs"]) == [f"{first}..{third}"]  # unknown revision is skipped, not guessed
    pair = data["pairs"][f"{first}..{third}"]
    assert pair["commit_count"] == 2
    assert [c["pr"] for c in pair["commits"]] == [13, 12]
    assert "\x01" not in pair["commits"][0]["subject"]
    assert pair["changed_files"] == ["b.txt", "tests_x.py"]
    assert pair["files_truncated"] is False


def test_same_revision_and_no_runs_give_no_pairs(tmp_path, monkeypatch):
    _git(tmp_path, "init", "-q")
    sha = _commit(tmp_path, "a.txt", "init")
    _retain(tmp_path, "evidence", 1, sha)
    _retain(tmp_path, "test-history", 2, sha)
    monkeypatch.setattr(run_changes, "ROOT", tmp_path)
    assert run_changes.build() == {"schema": 1, "pairs": {}}


def test_committed_file_has_valid_shape():
    data = json.loads(run_changes.OUT.read_text(encoding="utf-8"))
    assert data["schema"] == 1
    for key, pair in data["pairs"].items():
        older, _, newer = key.partition("..")
        assert len(older) == len(newer) == 40
        assert pair["commit_count"] >= len(pair["commits"])
        assert isinstance(pair["changed_files"], list)
