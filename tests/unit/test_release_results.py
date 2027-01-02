"""Test results published for one exact commit: the validator, the loader and the freshness statuses.

No network: downloads go through a fake.
"""

import base64
import gzip
import json
import subprocess
import sys
import urllib.error
from pathlib import Path

import pytest

from app.core import evidence_explorer, release_results

REPO_ROOT = Path(__file__).resolve().parents[2]
SHA = "a" * 40
OTHER = "b" * 40
RUN = "123456"


def _doc(sha=SHA, run=RUN, **over):
    records = [
        {"test_id": f"pytest::t{i}", "status": "PASS", "commit_sha": sha, "domain": "platform", "layer": "UNIT"}
        for i in range(3)
    ]
    doc = {
        "run_id": f"RUN-CI-{run}-{sha[:8].upper()}",
        "total_tests": 3,
        "passed_tests": 3,
        "failed_tests": 0,
        "skipped_tests": 0,
        "timestamp": "2027-01-02T10:00:00Z",
        "commit_sha": sha,
        "source": {"tested_revision": sha, "workflow_run_id": run},
        "records": records,
    }
    doc.update(over)
    return doc


def _encode(doc, raw=None):
    body = raw if raw is not None else json.dumps(doc).encode()
    return base64.b64encode(gzip.compress(body, mtime=0))


@pytest.mark.requirement("REQ-RESULTS-001")
def test_a_matching_file_is_accepted():
    doc = release_results.validate_encoded(_encode(_doc()), SHA, RUN)
    assert doc["commit_sha"] == SHA and len(doc["records"]) == 3


@pytest.mark.requirement("REQ-RESULTS-001")
@pytest.mark.parametrize(
    "mutate",
    [
        lambda d: d.update(commit_sha=OTHER),
        lambda d: d["source"].update(tested_revision=OTHER),
        lambda d: d["source"].update(workflow_run_id="999"),
        lambda d: d["records"][0].update(commit_sha=OTHER),
        lambda d: d.update(total_tests=4),
        lambda d: d.update(passed_tests=-1),
        lambda d: d.update(passed_tests=5),
        lambda d: d.update(records=[]),
        lambda d: d.update(run_id="../x"),
        lambda d: d["records"][0].update(evidence="token ghp_" + "a" * 30),
    ],
)
def test_a_file_for_another_commit_or_with_bad_content_is_rejected(mutate):
    doc = _doc()
    mutate(doc)
    with pytest.raises(release_results.InvalidResults):
        release_results.validate_encoded(_encode(doc), SHA, RUN)


@pytest.mark.requirement("REQ-RESULTS-001")
@pytest.mark.parametrize(
    "encoded",
    [b"!!not base64!!", base64.b64encode(b"not gzip"), _encode(None, raw=b"[1]"), _encode(None, raw=b"{")],
    ids=["not-base64", "not-gzip", "json-array", "broken-json"],
)
def test_garbage_is_rejected(encoded):
    with pytest.raises(release_results.InvalidResults):
        release_results.validate_encoded(encoded, SHA)


@pytest.mark.requirement("REQ-RESULTS-001")
def test_size_limits_hold(monkeypatch):
    monkeypatch.setattr(release_results, "MAX_ENCODED", 100)
    with pytest.raises(release_results.InvalidResults, match="too large"):
        release_results.validate_encoded(_encode(_doc()), SHA)
    monkeypatch.undo()
    monkeypatch.setattr(release_results, "MAX_RAW", 100)  # a compressed bomb is cut while decoding
    with pytest.raises(release_results.InvalidResults, match="too large"):
        release_results.validate_encoded(_encode(_doc()), SHA)


@pytest.mark.requirement("REQ-RESULTS-001")
@pytest.mark.parametrize("sha", ["A" * 40, "a" * 39, "a" * 41, "", None, "../" + "a" * 37])
def test_only_a_full_lowercase_commit_is_accepted(sha):
    with pytest.raises(release_results.InvalidResults):
        release_results.validate_encoded(_encode(_doc()), sha)


@pytest.fixture
def fake_download(monkeypatch):
    release_results.clear_cache()
    calls = []

    def factory(result):
        def download(url):
            calls.append(url)
            if isinstance(result, Exception):
                raise result
            return result

        monkeypatch.setattr(release_results, "_download", download)
        return calls

    yield factory
    release_results.clear_cache()


@pytest.mark.requirement("REQ-RESULTS-002")
def test_the_loader_reads_the_file_of_the_exact_commit_and_keeps_it(fake_download):
    calls = fake_download(_encode(_doc()))
    first = release_results.fetch_published_run(SHA)
    assert first and first["commit_sha"] == SHA
    assert release_results.fetch_published_run(SHA) is first  # a valid file never changes for a commit
    assert calls == [
        f"https://raw.githubusercontent.com/madhurprayag1-cpu/qa-intelligence-hub/test-results-data/results/{SHA}.json.gz.b64"
    ]


@pytest.mark.requirement("REQ-RESULTS-002")
@pytest.mark.parametrize(
    "failure",
    [
        urllib.error.HTTPError("u", 404, "nf", {}, None),
        urllib.error.HTTPError("u", 500, "err", {}, None),
        urllib.error.URLError("offline"),
        TimeoutError(),
    ],
)
def test_a_missing_or_unreachable_file_gives_none_and_is_retried_later(fake_download, failure, monkeypatch):
    calls = fake_download(failure)
    assert release_results.fetch_published_run(SHA) is None
    assert release_results.fetch_published_run(SHA) is None
    assert len(calls) == 1  # not hammered within the retry window
    monkeypatch.setattr(release_results, "MISSING_RETRY_SECONDS", -1)
    release_results.clear_cache()
    assert release_results.fetch_published_run(SHA) is None
    assert len(calls) == 2


@pytest.mark.requirement("REQ-RESULTS-002")
def test_a_file_for_another_commit_is_never_used(fake_download):
    fake_download(_encode(_doc(sha=OTHER)))
    assert release_results.fetch_published_run(SHA) is None


@pytest.mark.requirement("REQ-RESULTS-002")
def test_no_request_without_a_full_commit_or_when_switched_off(fake_download, monkeypatch):
    calls = fake_download(_encode(_doc()))
    assert release_results.fetch_published_run(None) is None
    assert release_results.fetch_published_run("abc1234") is None
    monkeypatch.setenv("PUBLISHED_RESULTS_DISABLED", "1")
    assert release_results.fetch_published_run(SHA) is None
    assert calls == []


@pytest.mark.requirement("REQ-RESULTS-002")
def test_the_host_is_fixed_and_redirects_are_refused(monkeypatch):
    monkeypatch.setenv("RESULTS_REPOSITORY", "evil.example/../x y")  # not a valid owner/name
    assert release_results.results_url(SHA).startswith("https://raw.githubusercontent.com/madhurprayag1-cpu/")
    with pytest.raises(release_results.InvalidResults):
        release_results._download("https://evil.example/results/x")
    assert release_results._NoRedirect().redirect_request(None, None, 302, "Found", {}, "https://evil.example/") is None


# --- how the explorer uses it ---------------------------------------------------


def _at(status_doc_sha, serving, timestamp, published=False):
    return evidence_explorer._evidence_freshness(status_doc_sha, serving, timestamp, published=published)


@pytest.mark.requirement("REQ-RESULTS-003")
def test_freshness_statuses():
    from datetime import datetime, timedelta, timezone

    now = datetime.now(timezone.utc)
    recent = (now - timedelta(days=2)).isoformat()
    old = (now - timedelta(days=30)).isoformat()
    assert _at(SHA, SHA, recent, True)["status"] == "CURRENT_REVISION"
    assert _at(SHA, SHA, recent, True)["source"] == "published_for_revision"
    assert _at(SHA, SHA, recent)["source"] == "stored"
    assert _at(SHA, OTHER, recent)["status"] == "RECENT_REVISION"
    assert _at(SHA, OTHER, old)["status"] == "HISTORICAL_REVISION"
    assert _at(SHA, OTHER, None)["status"] == "HISTORICAL_REVISION"
    assert _at(SHA, OTHER, "not a date")["status"] == "HISTORICAL_REVISION"
    assert _at(SHA, None, recent)["status"] == "UNKNOWN"
    assert _at(None, OTHER, recent)["status"] == "UNKNOWN"
    assert _at(SHA, OTHER, recent)["snapshot_age_days"] == pytest.approx(2, abs=0.01)


@pytest.mark.requirement("REQ-RESULTS-003")
def test_the_explorer_shows_the_published_results_of_the_serving_commit(fake_download, monkeypatch):
    fake_download(_encode(_doc()))
    monkeypatch.setenv("VERCEL_GIT_COMMIT_SHA", SHA)
    monkeypatch.delenv("APP_REVISION", raising=False)
    page = evidence_explorer.get_paginated_tests()
    assert page["run_id"] == f"RUN-CI-{RUN}-AAAAAAAA"
    assert page["total"] == 3
    fresh = page["evidence_freshness"]
    assert (fresh["status"], fresh["source"]) == ("CURRENT_REVISION", "published_for_revision")
    assert fresh["snapshot_commit_sha"] == fresh["serving_commit_sha"] == SHA
    assert SHA in {run["commit_sha"] for run in evidence_explorer.get_all_runs()}


@pytest.mark.requirement("REQ-RESULTS-003")
def test_without_published_results_the_explorer_falls_back_to_stored_ones(fake_download, monkeypatch):
    fake_download(urllib.error.HTTPError("u", 404, "nf", {}, None))
    monkeypatch.setenv("VERCEL_GIT_COMMIT_SHA", OTHER)
    page = evidence_explorer.get_paginated_tests()
    fresh = page["evidence_freshness"]
    assert fresh["source"] == "stored" and fresh["status"] != "CURRENT_REVISION"
    assert page["run_id"] != f"RUN-CI-{RUN}-AAAAAAAA"


@pytest.mark.requirement("REQ-RESULTS-003")
def test_ci_and_local_runs_never_look_for_published_results(fake_download, monkeypatch):
    calls = fake_download(_encode(_doc()))
    monkeypatch.delenv("VERCEL_GIT_COMMIT_SHA", raising=False)
    monkeypatch.delenv("APP_REVISION", raising=False)
    monkeypatch.setenv("GITHUB_SHA", SHA)
    evidence_explorer.get_paginated_tests()
    assert calls == []


# --- the command the workflows run ---------------------------------------------


def _cli(tmp_path, doc, *extra):
    path = tmp_path / "f.json.gz.b64"
    path.write_bytes(_encode(doc))
    return subprocess.run(
        [
            sys.executable,
            "-I",
            str(REPO_ROOT / "backend/app/core/release_results.py"),
            "verify",
            "--file",
            str(path),
            "--sha",
            SHA,
            *extra,
        ],
        capture_output=True,
        text=True,
        check=False,
    )


@pytest.mark.requirement("REQ-RESULTS-004")
def test_the_command_checks_a_file_without_installing_anything(tmp_path):
    ok = _cli(tmp_path, _doc(), "--run-id", RUN)
    assert ok.returncode == 0 and json.loads(ok.stdout)["passed"] == 3
    assert _cli(tmp_path, _doc(sha=OTHER)).returncode == 1


@pytest.mark.requirement("REQ-RESULTS-004")
def test_the_release_check_rejects_a_recorded_failure(tmp_path):
    failing = _doc(passed_tests=2, failed_tests=1)
    assert _cli(tmp_path, failing).returncode == 0  # publishing records it honestly
    assert _cli(tmp_path, failing, "--require-no-failures").returncode == 1
