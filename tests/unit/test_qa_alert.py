"""Unit tests for qa-engine/qa_alert.py (one GitHub issue per alert source)."""

import json
from datetime import datetime, timedelta, timezone

import pytest
import qa_alert
from qa_alert import HttpResponse

TOKEN = "ghs_synthetic_token_value_123"
WEBHOOK = "https://hooks.slack.example/services/T000/B000/synthetic-secret"
API = "https://api.github.com/repos/acme/hub"
RUN_URL = "https://github.com/acme/hub/actions/runs/42"
ENV = {"GITHUB_TOKEN": TOKEN, "GITHUB_REPOSITORY": "acme/hub"}
MARKER = "<!-- qa-alert-source: post-deploy-smoke -->"
SHA = "a" * 40


def _resp(status, payload=None):
    return HttpResponse(status, json.dumps(payload).encode() if payload is not None else b"")


def _issue(number, body, pull_request=False):
    item = {
        "number": number,
        "body": body,
        "html_url": f"https://github.com/acme/hub/issues/{number}",
        "updated_at": (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat(),
    }
    if pull_request:
        item["pull_request"] = {"url": "x"}
    return item


class FakeHttp:
    """Records every call; answers from open issue pages and per-route overrides."""

    def __init__(self, open_pages=None, overrides=None):
        self.open_pages = open_pages or []
        self.overrides = overrides or {}
        self.calls = []

    def __call__(self, method, url, headers, body):
        payload = json.loads(body) if body else None
        self.calls.append({"method": method, "url": url, "headers": headers, "payload": payload})
        for (m, prefix), response in self.overrides.items():
            if m == method and url.startswith(prefix):
                return response
        if method == "GET" and url.startswith(f"{API}/issues?"):
            page = int(url.split("page=")[-1])
            return _resp(200, self.open_pages[page - 1] if page <= len(self.open_pages) else [])
        if method == "POST" and url == f"{API}/labels":
            return _resp(201, {"name": "qa-alert"})
        if method == "POST" and url == f"{API}/issues":
            return _resp(201, _issue(7, payload["body"]))
        if method == "POST" and url.endswith("/comments"):
            return _resp(201, {"id": 1})
        if method == "PATCH":
            return _resp(200, {"state": "closed"})
        if url == WEBHOOK:
            return HttpResponse(200, b"ok")
        return _resp(404, {"message": "Not Found"})

    def writes(self):
        return [c for c in self.calls if c["method"] != "GET" and c["url"] != WEBHOOK]

    def slack_calls(self):
        return [c for c in self.calls if c["url"] == WEBHOOK]


def _run(http, status="failure", env=None, extra=None, measured=True):
    measurement = []
    if status == "success" and measured:
        measurement = [
            "--revision",
            SHA,
            "--expected-revision",
            SHA,
            "--measurement-status",
            "pass",
            "--measured-at",
            datetime.now(timezone.utc).isoformat(),
        ]
    argv = [
        "--source",
        "post-deploy-smoke",
        "--status",
        status,
        "--title",
        "Smoke failed",
        "--run-url",
        RUN_URL,
        "--revision",
        "abc123",
        *measurement,
        *(extra or []),
    ]
    return qa_alert.main(argv, request=http, env=dict(ENV if env is None else env))


def test_failure_creates_issue_and_ensures_label():
    http = FakeHttp()
    assert _run(http) == 0
    writes = http.writes()
    assert [(c["method"], c["url"]) for c in writes] == [("POST", f"{API}/labels"), ("POST", f"{API}/issues")]
    assert writes[0]["payload"] == {"name": "qa-alert", "color": "d73a4a", "description": "Automated QA alert"}
    issue = writes[1]["payload"]
    assert issue["title"] == "[qa-alert] Smoke failed"
    assert issue["labels"] == ["qa-alert"]
    assert issue["body"].startswith(MARKER)
    assert RUN_URL in issue["body"] and "abc123" in issue["body"] and "**failure**" in issue["body"]
    assert writes[0]["headers"]["Authorization"] == f"Bearer {TOKEN}"


def test_label_already_exists_is_ok():
    exists = _resp(422, {"message": "Validation Failed", "errors": [{"code": "already_exists"}]})
    http = FakeHttp(overrides={("POST", f"{API}/labels"): exists})
    assert _run(http) == 0
    assert any(c["url"] == f"{API}/issues" and c["method"] == "POST" for c in http.calls)


def test_label_other_422_is_an_error():
    invalid = _resp(422, {"message": "Validation Failed", "errors": [{"code": "invalid"}]})
    http = FakeHttp(overrides={("POST", f"{API}/labels"): invalid})
    assert _run(http) == 1
    assert not any(c["url"] == f"{API}/issues" and c["method"] == "POST" for c in http.calls)


def test_second_failure_comments_instead_of_duplicate():
    http = FakeHttp(open_pages=[[_issue(7, f"{MARKER}\nold")]])
    assert _run(http) == 0
    writes = http.writes()
    assert [(c["method"], c["url"]) for c in writes] == [("POST", f"{API}/issues/7/comments")]
    assert RUN_URL in writes[0]["payload"]["body"]


def test_marker_match_ignores_other_sources_and_pull_requests_and_pages():
    page1 = [
        _issue(1, "<!-- qa-alert-source: nightly-performance -->"),
        _issue(2, f"{MARKER}", pull_request=True),
        _issue(3, None),
    ]
    page2 = [_issue(9, f"{MARKER}\nbody")]
    http = FakeHttp(open_pages=[page1, page2])
    assert _run(http) == 0
    assert [c["url"] for c in http.writes()] == [f"{API}/issues/9/comments"]
    gets = [c["url"] for c in http.calls if c["method"] == "GET"]
    assert "state=open" in gets[0] and "labels=qa-alert" in gets[0] and "per_page=100" in gets[0]
    assert gets[0].endswith("page=1") and gets[1].endswith("page=2")


def test_marker_prefix_of_other_source_does_not_match():
    other = _issue(4, "<!-- qa-alert-source: post-deploy-smoke-eu -->")
    http = FakeHttp(open_pages=[[other]])
    assert _run(http) == 0
    assert any(c["url"] == f"{API}/issues" and c["method"] == "POST" for c in http.calls)


def test_success_closes_open_issue():
    http = FakeHttp(open_pages=[[_issue(7, MARKER)]])
    assert _run(http, status="success") == 0
    writes = http.writes()
    assert [(c["method"], c["url"]) for c in writes] == [
        ("POST", f"{API}/issues/7/comments"),
        ("PATCH", f"{API}/issues/7"),
    ]
    assert writes[0]["payload"] == {"body": f"Recovered in {RUN_URL}"}
    assert writes[1]["payload"] == {"state": "closed", "state_reason": "completed"}


def test_success_without_open_issue_makes_no_writes():
    http = FakeHttp(open_pages=[[_issue(1, "<!-- qa-alert-source: other -->")]])
    assert _run(http, status="success", env={**ENV, "SLACK_WEBHOOK_URL": WEBHOOK}) == 0
    assert http.writes() == []
    assert http.slack_calls() == []


@pytest.mark.parametrize("status", ["cancelled", "skipped"])
def test_cancelled_and_skipped_do_nothing(status):
    http = FakeHttp()
    assert _run(http, status=status) == 0
    assert http.calls == []


def test_slack_called_only_when_configured(capsys):
    http = FakeHttp()
    assert _run(http) == 0
    assert http.slack_calls() == []
    assert "Slack not configured, skipped" in capsys.readouterr().out

    http = FakeHttp()
    assert _run(http, env={**ENV, "SLACK_WEBHOOK_URL": WEBHOOK}) == 0
    (call,) = http.slack_calls()
    text = call["payload"]["text"]
    assert "post-deploy-smoke" in text and RUN_URL in text and "issues/7" in text
    assert "Authorization" not in call["headers"]


def test_slack_recovered_message_on_close():
    http = FakeHttp(open_pages=[[_issue(7, MARKER)]])
    assert _run(http, status="success", env={**ENV, "SLACK_WEBHOOK_URL": WEBHOOK}) == 0
    (call,) = http.slack_calls()
    assert "recovered" in call["payload"]["text"]


@pytest.mark.parametrize("slack_response", [HttpResponse(500, b"boom"), HttpResponse(0, b"", "URLError: timed out")])
def test_slack_error_does_not_fail(slack_response, capsys):
    http = FakeHttp(overrides={("POST", WEBHOOK): slack_response})
    assert _run(http, env={**ENV, "SLACK_WEBHOOK_URL": WEBHOOK}) == 0
    assert "Slack notification failed" in capsys.readouterr().err


def test_github_500_exits_1(capsys):
    http = FakeHttp(overrides={("GET", f"{API}/issues?"): _resp(500, {"message": "Server Error"})})
    assert _run(http) == 1
    err = capsys.readouterr().err
    assert "GitHub API GET /issues -> 500" in err
    assert http.writes() == []


def test_github_network_error_exits_1():
    http = FakeHttp(overrides={("GET", f"{API}/issues?"): HttpResponse(0, b"", "URLError: timed out")})
    assert _run(http) == 1


@pytest.mark.parametrize("source", ["Bad", "-lead", "has space", "a" * 65, "x/../y", ""])
def test_invalid_source_rejected(source, capsys):
    http = FakeHttp()
    rc = qa_alert.main([f"--source={source}", "--status", "failure", "--title", "t"], request=http, env=dict(ENV))
    assert rc == 2
    assert "invalid --source" in capsys.readouterr().err
    assert http.calls == []


def test_non_https_run_url_rejected():
    http = FakeHttp()
    assert _run(http, extra=["--run-url", "http://example.test/run"]) == 2
    assert http.calls == []


def test_missing_token_is_bad_input():
    http = FakeHttp()
    assert _run(http, env={"GITHUB_REPOSITORY": "acme/hub"}) == 2
    assert http.calls == []


def test_dry_run_makes_no_network_calls_and_prints_plan(capsys, tmp_path):
    summary = tmp_path / "s.md"
    summary.write_text("x" * 70_000, encoding="utf-8")
    http = FakeHttp()
    rc = _run(http, env={"SLACK_WEBHOOK_URL": WEBHOOK}, extra=["--dry-run", "--summary-file", str(summary)])
    assert rc == 0
    assert http.calls == []
    out = capsys.readouterr().out
    plan = json.loads(out)
    assert plan["dry_run"] is True and plan["marker"] == MARKER and plan["slack_configured"] is True
    assert 60_000 <= plan["summary_chars"] < 60_200
    assert WEBHOOK not in out


def test_token_and_webhook_never_in_output(capsys):
    leaky = _resp(500, {"message": f"bad credentials {TOKEN}"})
    http = FakeHttp(overrides={("GET", f"{API}/issues?"): leaky})
    env = {**ENV, "SLACK_WEBHOOK_URL": WEBHOOK}
    assert _run(http, env=env) == 1
    http = FakeHttp(overrides={("POST", WEBHOOK): HttpResponse(0, b"", f"URLError: {WEBHOOK} unreachable")})
    assert _run(http, env=env) == 0
    http = FakeHttp(open_pages=[[_issue(7, MARKER)]])
    assert _run(http, status="success", env=env) == 0
    captured = capsys.readouterr()
    for stream in (captured.out, captured.err):
        assert TOKEN not in stream
        assert WEBHOOK not in stream


def test_repeat_failure_comments_but_sends_no_slack(capsys):
    # One Slack message per incident: the issue already exists, so a repeated
    # failure only adds a GitHub comment.
    http = FakeHttp(open_pages=[[_issue(7, f"{MARKER}\nold")]])
    assert _run(http, env={**ENV, "SLACK_WEBHOOK_URL": WEBHOOK}) == 0
    assert [(c["method"], c["url"]) for c in http.writes()] == [("POST", f"{API}/issues/7/comments")]
    assert http.slack_calls() == []
    assert "Slack skipped: issue #7 already open" in capsys.readouterr().out


def test_one_slack_message_per_incident():
    env = {**ENV, "SLACK_WEBHOOK_URL": WEBHOOK}
    first = FakeHttp()
    assert _run(first, env=env) == 0
    (opened,) = first.slack_calls()
    assert "failing" in opened["payload"]["text"]
    for _ in range(3):
        again = FakeHttp(open_pages=[[_issue(7, MARKER)]])
        assert _run(again, env=env) == 0
        assert again.slack_calls() == []
    recovered = FakeHttp(open_pages=[[_issue(7, MARKER)]])
    assert _run(recovered, status="success", env=env) == 0
    (closed,) = recovered.slack_calls()
    assert "recovered" in closed["payload"]["text"]


def test_dry_run_plan_says_slack_only_for_new_issue(capsys):
    assert _run(FakeHttp(), env={"SLACK_WEBHOOK_URL": WEBHOOK}, extra=["--dry-run"]) == 0
    actions = json.loads(capsys.readouterr().out)["actions"]
    assert "if open: add comment (no Slack message)" in actions
    assert "notify Slack only if a new issue was created and Slack is configured" in actions


@pytest.mark.parametrize(
    "scenario",
    [
        "not-measured",
        "failed-measurement",
        "wrong-revision",
        "short-expected-sha",
        "wrong-expected-sha",
        "malformed-time",
        "stale-time",
        "future-time",
    ],
)
def test_measured_source_unknown_or_stale_success_never_closes(scenario):
    now = datetime.now(timezone.utc)
    extra = {
        "not-measured": ["--measurement-status", "not_measured"],
        "failed-measurement": ["--measurement-status", "fail"],
        "wrong-revision": ["--revision", "b" * 40],
        "short-expected-sha": ["--expected-revision", "abc123"],
        "wrong-expected-sha": ["--expected-revision", "b" * 40],
        "malformed-time": ["--measured-at", "garbage"],
        "stale-time": ["--measured-at", (now - timedelta(hours=2)).isoformat()],
        "future-time": ["--measured-at", (now + timedelta(minutes=2)).isoformat()],
    }[scenario]
    http = FakeHttp(open_pages=[[_issue(7, MARKER)]])
    assert _run(http, status="success", env={**ENV, "SLACK_WEBHOOK_URL": WEBHOOK}, extra=extra) == 0
    assert http.writes() == []
    assert http.slack_calls() == []


@pytest.mark.parametrize("source", ["post-deploy-smoke", "post-deploy-smoke-release"])
def test_monitored_source_legacy_success_without_evidence_is_not_recovery(source):
    http = FakeHttp(open_pages=[[_issue(7, f"<!-- qa-alert-source: {source} -->")]])
    assert _run(http, status="success", measured=False, extra=["--source", source]) == 0
    assert http.calls == []


def test_not_measured_status_does_not_close_incident():
    http = FakeHttp(open_pages=[[_issue(7, MARKER)]])
    assert _run(http, status="not_measured") == 0
    assert http.calls == []


def test_out_of_order_success_cannot_close_newer_incident():
    issue = _issue(7, MARKER)
    issue["updated_at"] = datetime.now(timezone.utc).isoformat()
    http = FakeHttp(open_pages=[[issue]])
    extra = ["--measured-at", (datetime.now(timezone.utc) - timedelta(seconds=5)).isoformat()]
    assert _run(http, status="success", extra=extra) == 0
    assert not http.writes()


def test_unknown_incident_age_blocks_closure():
    issue = _issue(7, MARKER)
    issue.pop("updated_at")
    http = FakeHttp(open_pages=[[issue]])
    assert _run(http, status="success") == 0
    assert not http.writes()


def test_uninstrumented_source_retains_legacy_recovery():
    http = FakeHttp(open_pages=[[_issue(7, "<!-- qa-alert-source: nightly-cross-browser -->")]])
    assert _run(http, status="success", measured=False, extra=["--source", "nightly-cross-browser"]) == 0
    assert [c["method"] for c in http.writes()] == ["POST", "PATCH"]


def test_summary_marker_cannot_close_unrelated_incident():
    unrelated = _issue(3, "<!-- qa-alert-source: other -->\n\nSummary:\n" + MARKER)
    http = FakeHttp(open_pages=[[unrelated]])
    assert _run(http, status="success") == 0
    assert http.writes() == []


def test_multiple_exact_marker_matches_fail_closed():
    http = FakeHttp(open_pages=[[_issue(2, MARKER), _issue(3, MARKER)]])
    assert _run(http, status="success") == 1
    assert http.writes() == []


def test_incomplete_issue_scan_cannot_create_duplicate(monkeypatch):
    monkeypatch.setattr(qa_alert, "MAX_PAGES", 1)
    http = FakeHttp(open_pages=[[_issue(2, "unrelated")]])
    assert _run(http) == 1
    assert http.writes() == []
