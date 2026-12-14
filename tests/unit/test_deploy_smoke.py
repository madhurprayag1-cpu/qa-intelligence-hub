"""Unit tests for qa-engine/deploy_smoke.py (post-deploy synthetic smoke)."""
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

import deploy_smoke
from deploy_smoke import (
    DEFAULT_CONFIG,
    HttpResult,
    SmokeConfigError,
    build_report,
    load_profile,
    make_fetcher,
    render_markdown,
    run_checks,
    validate_base_url,
)

BASE = "https://qa-intelligence-abc123xyz-qa-intelligence-hub.vercel.app"
HTML = (b'<!doctype html><html><head><title>QA Intelligence Hub</title>'
        b'<script type="module" crossorigin src="/assets/index-abc.js"></script>'
        b'<link rel="stylesheet" crossorigin href="/assets/index-def.css"></head>'
        b'<body><div id="root"></div></body></html>')
HEALTH = {"status": "healthy", "service": "qa-intelligence-hub-api",
          "environment": "production", "public_demo_read_only": True}
SECURITY_HEADERS = {"x-request-id": "req_1", "x-content-type-options": "nosniff", "x-frame-options": "DENY"}


def _json(payload, status=200, headers=None):
    return HttpResult(status, {"content-type": "application/json", **(headers or {})},
                      json.dumps(payload).encode(), 12.0)


def _healthy_site():
    return {
        f"{BASE}/health": _json(HEALTH, headers=SECURITY_HEADERS),
        f"{BASE}/": HttpResult(200, {"content-type": "text/html; charset=utf-8"}, HTML, 20.0),
        f"{BASE}/smoke-check/deep-link": HttpResult(200, {"content-type": "text/html"}, HTML, 20.0),
        f"{BASE}/assets/index-abc.js": HttpResult(200, {"content-type": "text/javascript"}, b"x", 5.0),
        f"{BASE}/assets/index-def.css": HttpResult(200, {"content-type": "text/css"}, b"x", 5.0),
        f"{BASE}/airports": _json([{"code": "AMS", "name": "Schiphol", "city": "Amsterdam",
                                    "country": "Netherlands"}]),
        f"{BASE}/openapi.json": _json({"paths": {"/health": {}, "/airports": {}, "/search/flights": {}}}),
    }


class FakeSite:
    """Fetcher stub: a URL map, with optional per-URL response sequences."""

    def __init__(self, responses):
        self.responses = responses
        self.calls = []

    def __call__(self, url):
        self.calls.append(url)
        value = self.responses.get(url, HttpResult(404, {}, b"", 1.0))
        return value.pop(0) if isinstance(value, list) else value


def _production_checks():
    return load_profile(DEFAULT_CONFIG, "production")["checks"]


def _run(site, checks=None, attempts=3):
    return run_checks(BASE, checks or _production_checks(), site, attempts=attempts,
                      delay_s=0, sleep=lambda _s: None)


def _failures(results):
    return {r.name: r.failures for r in results if not r.passed}


# --- config -----------------------------------------------------------------

def test_repository_config_profiles_load():
    for profile in ("production", "preview"):
        loaded = load_profile(DEFAULT_CONFIG, profile)
        assert loaded["checks"] and loaded["allowed_host_patterns"]


def test_production_profile_requires_read_only_demo():
    health = next(c for c in _production_checks() if c["path"] == "/health")
    assert health["json_equals"]["public_demo_read_only"] is True


@pytest.mark.parametrize("config, message", [
    ({"schema_version": 2, "profiles": {}}, "schema_version"),
    ({"schema_version": 1, "allowed_host_patterns": ["x\\.vercel\\.app"], "profiles": {}}, "unknown profile"),
    ({"schema_version": 1, "allowed_host_patterns": ["x\\.vercel\\.app"], "profiles": {"p": {"checks": []}}},
     "no checks"),
    ({"schema_version": 1, "allowed_host_patterns": ["x\\.vercel\\.app"],
      "profiles": {"p": {"checks": [{"name": "a", "path": "/", "typo": 1}]}}}, "unknown keys"),
    ({"schema_version": 1, "allowed_host_patterns": ["x\\.vercel\\.app"],
      "profiles": {"p": {"checks": [{"name": "a", "path": "health"}]}}}, "path starting with /"),
    ({"schema_version": 1, "profiles": {"p": {"checks": [{"name": "a", "path": "/"}]}}},
     "allowed_host_patterns"),
    ({"schema_version": 1, "allowed_host_patterns": ["("],
      "profiles": {"p": {"checks": [{"name": "a", "path": "/"}]}}}, "invalid allowed_host_patterns"),
])
def test_invalid_config_is_rejected(tmp_path, config, message):
    path = tmp_path / "smoke.json"
    path.write_text(json.dumps(config), encoding="utf-8")
    with pytest.raises(SmokeConfigError, match=message):
        load_profile(path, "p")


# --- URL safety (SSRF guard) -------------------------------------------------

PATTERNS = load_profile(DEFAULT_CONFIG, "production")["allowed_host_patterns"]


@pytest.mark.parametrize("url", [
    "https://qa-intelligence-hub-flax.vercel.app",
    "https://qa-intelligence-1x2uefdcq-qa-intelligence-hub.vercel.app",
    "https://qa-intelligence-hub-git-claude-proje-0cfae5-qa-intelligence-hub.vercel.app",
])
def test_project_hosts_are_allowed(url):
    assert validate_base_url(url + "/some/path", PATTERNS) == url


@pytest.mark.parametrize("url", [
    "http://qa-intelligence-hub-flax.vercel.app",                 # not https
    "https://evil.example.com",                                   # foreign host
    "https://attacker.vercel.app",                                # other *.vercel.app deployment
    "https://qa-intelligence-1x2uefdcq-other-team.vercel.app",    # other team scope
    "https://qa-intelligence-hub-flax.vercel.app.evil.com",       # suffix trick
    "https://xqa-intelligence-hub-flax.vercel.app",               # prefix trick (full match)
    "https://qa-intelligence-hub-flax.vercel.app:8443",           # port
    "https://user:pw@qa-intelligence-hub-flax.vercel.app",        # credentials
    "https://qa-intelligence-hub-flax.vercel.app/?next=http://x", # query
    "https://169.254.169.254",                                    # metadata IP
])
def test_disallowed_urls_are_rejected(url):
    with pytest.raises(SmokeConfigError):
        validate_base_url(url, PATTERNS)


# --- checks -------------------------------------------------------------------

def test_healthy_deployment_passes_every_check():
    results = _run(FakeSite(_healthy_site()))
    assert _failures(results) == {}
    assert all(r.attempts == 1 for r in results)


def test_spa_assets_are_fetched():
    site = FakeSite(_healthy_site())
    _run(site)
    assert f"{BASE}/assets/index-abc.js" in site.calls
    assert f"{BASE}/assets/index-def.css" in site.calls


def test_missing_asset_fails_spa_shell():
    responses = _healthy_site()
    responses[f"{BASE}/assets/index-abc.js"] = HttpResult(404, {}, b"", 1.0)
    failures = _failures(_run(FakeSite(responses)))
    assert failures == {"spa-shell": ["asset /assets/index-abc.js returned 404"]}


def test_html_without_bundle_fails():
    responses = _healthy_site()
    responses[f"{BASE}/"] = HttpResult(200, {"content-type": "text/html"},
                                       b'<title>QA Intelligence Hub</title><div id="root"></div>', 1.0)
    assert "references no" in _failures(_run(FakeSite(responses)))["spa-shell"][0]


def test_asset_served_as_spa_fallback_html_fails():
    # A missing bundle can fall through to the /(.*) -> /index.html rewrite.
    responses = _healthy_site()
    responses[f"{BASE}/assets/index-abc.js"] = HttpResult(200, {"content-type": "text/html; charset=utf-8"},
                                                          HTML, 1.0)
    failures = _failures(_run(FakeSite(responses)))["spa-shell"]
    assert len(failures) == 1 and "served as 'text/html; charset=utf-8'" in failures[0]


def test_css_asset_with_wrong_content_type_fails():
    responses = _healthy_site()
    responses[f"{BASE}/assets/index-def.css"] = HttpResult(200, {}, b"x", 1.0)
    assert "no content-type" in _failures(_run(FakeSite(responses)))["spa-shell"][0]


@pytest.mark.parametrize("path, check", [
    ("/health", "api-health"), ("/airports", "db-backed-airports"), ("/openapi.json", "openapi-contract"),
])
def test_json_null_body_fails_asserted_checks(path, check):
    responses = _healthy_site()
    headers = SECURITY_HEADERS if path == "/health" else {}
    responses[f"{BASE}{path}"] = HttpResult(200, {"content-type": "application/json", **headers}, b"null", 1.0)
    assert "JSON body is null" in _failures(_run(FakeSite(responses)))[check]


def test_unhealthy_and_writable_production_fails():
    responses = _healthy_site()
    responses[f"{BASE}/health"] = _json({**HEALTH, "status": "degraded", "public_demo_read_only": False},
                                        headers=SECURITY_HEADERS)
    failures = _failures(_run(FakeSite(responses)))["api-health"]
    assert "json 'status' expected 'healthy', got 'degraded'" in failures
    assert "json 'public_demo_read_only' expected True, got False" in failures


def test_missing_security_headers_fail():
    responses = _healthy_site()
    responses[f"{BASE}/health"] = _json(HEALTH, headers={"x-request-id": "r"})
    failures = _failures(_run(FakeSite(responses)))["api-health"]
    assert "header 'x-content-type-options' is None, expected 'nosniff'" in failures


def test_empty_airport_list_fails_db_check():
    responses = _healthy_site()
    responses[f"{BASE}/airports"] = _json([])
    assert _failures(_run(FakeSite(responses)))["db-backed-airports"] == [
        "expected a JSON list with >= 1 items, got 0"]


def test_airport_item_missing_keys_fails():
    responses = _healthy_site()
    responses[f"{BASE}/airports"] = _json([{"code": "AMS"}])
    assert "missing keys" in _failures(_run(FakeSite(responses)))["db-backed-airports"][0]


def test_openapi_missing_path_fails():
    responses = _healthy_site()
    responses[f"{BASE}/openapi.json"] = _json({"paths": {"/health": {}}})
    assert _failures(_run(FakeSite(responses)))["openapi-contract"] == [
        "OpenAPI paths missing ['/airports', '/search/flights']"]


def test_html_served_instead_of_json_fails():
    # A broken rewrite serves the SPA shell for an API path with status 200.
    responses = _healthy_site()
    responses[f"{BASE}/airports"] = HttpResult(200, {"content-type": "text/html"}, HTML, 1.0)
    failures = _failures(_run(FakeSite(responses)))["db-backed-airports"]
    assert any("content-type" in f for f in failures)
    assert any("not valid JSON" in f for f in failures)


def test_slow_response_fails_latency_budget():
    responses = _healthy_site()
    slow = _json(HEALTH, headers=SECURITY_HEADERS)
    slow.latency_ms = 999_999.0
    responses[f"{BASE}/health"] = slow
    assert "latency" in _failures(_run(FakeSite(responses)))["api-health"][0]


def test_cold_start_5xx_is_retried_then_passes():
    responses = _healthy_site()
    responses[f"{BASE}/health"] = [HttpResult(503, {}, b"", 1.0), _json(HEALTH, headers=SECURITY_HEADERS)]
    results = _run(FakeSite(responses))
    health = next(r for r in results if r.name == "api-health")
    assert health.passed and health.attempts == 2


def test_persistent_network_error_fails_after_all_attempts():
    responses = _healthy_site()
    responses[f"{BASE}/health"] = HttpResult(0, {}, b"", 1.0, error="URLError: timed out")
    health = next(r for r in _run(FakeSite(responses), attempts=3) if r.name == "api-health")
    assert not health.passed and health.attempts == 3
    assert health.failures == ["request failed: URLError: timed out"]


def test_4xx_is_not_retried():
    responses = _healthy_site()
    responses[f"{BASE}/health"] = HttpResult(401, {}, b"", 1.0)
    health = next(r for r in _run(FakeSite(responses)) if r.name == "api-health")
    assert health.attempts == 1 and health.failures == ["status 401, expected 200"]


# --- report ---------------------------------------------------------------------

def test_report_records_revision_and_verdict(monkeypatch):
    monkeypatch.setenv("SMOKE_REVISION", "abc123")
    monkeypatch.setenv("SMOKE_ENVIRONMENT", "Production")
    responses = _healthy_site()
    responses[f"{BASE}/airports"] = _json([])
    report = build_report(BASE, "production", _run(FakeSite(responses)))
    assert report["verdict"] == "FAIL"
    assert report["revision"] == "abc123" and report["environment"] == "Production"
    assert report["summary"] == {"total": 5, "passed": 4, "failed": 1}
    markdown = render_markdown(report)
    assert "Post-deploy smoke: FAIL" in markdown and "`abc123`" in markdown


def test_report_without_checks_is_not_a_pass():
    assert build_report(BASE, "p", [])["verdict"] == "FAIL"


def test_missing_revision_is_reported_unknown(monkeypatch):
    monkeypatch.delenv("SMOKE_REVISION", raising=False)
    monkeypatch.delenv("GITHUB_SHA", raising=False)
    assert build_report(BASE, "p", [])["revision"] == "unknown"



# --- deployed revision ----------------------------------------------------------------

SHA = "0123456789abcdef0123456789abcdef01234567"


def _site_serving(revision):
    responses = _healthy_site()
    payload = dict(HEALTH) if revision is None else {**HEALTH, "revision": revision}
    responses[f"{BASE}/health"] = _json(payload, headers=SECURITY_HEADERS)
    return FakeSite(responses)


def _cli(tmp_path, monkeypatch, site, *extra):
    monkeypatch.setattr(deploy_smoke, "make_fetcher", lambda *_a, **_k: site)
    out_json, out_md = tmp_path / "smoke.json", tmp_path / "smoke.md"
    code = deploy_smoke.main(["--base-url", BASE, "--profile", "production", "--retry-delay", "0",
                              "--revision-poll-interval", "0", "--output-json", str(out_json), "--output-markdown", str(out_md), *extra])
    return code, json.loads(out_json.read_text()), out_md.read_text()


@pytest.fixture
def no_revision_env(monkeypatch):
    monkeypatch.delenv("SMOKE_EXPECTED_REVISION", raising=False)
    monkeypatch.delenv("SMOKE_WARN_REVISION", raising=False)
    return monkeypatch


def test_matching_revision_passes_and_reuses_health_response(tmp_path, no_revision_env):
    site = _site_serving(SHA)
    code, report, markdown = _cli(tmp_path, no_revision_env, site, "--expected-revision", SHA.upper())
    assert code == 0 and report["verdict"] == "PASS"
    assert report["served_revision"] == SHA and report["revision_drift"] is False
    assert f"Served revision: `{SHA}`" in markdown
    assert site.calls.count(f"{BASE}/health") == 1  # no second request


@pytest.mark.parametrize("served, expected", [(SHA, SHA[:7]), (SHA[:12], SHA)])
def test_short_sha_prefix_matches(tmp_path, no_revision_env, served, expected):
    code, report, _ = _cli(tmp_path, no_revision_env, _site_serving(served), "--expected-revision", expected)
    assert code == 0 and report["verdict"] == "PASS"


def test_revision_mismatch_fails(tmp_path, no_revision_env):
    code, report, markdown = _cli(tmp_path, no_revision_env, _site_serving("abcdef1234567"),
                                  "--expected-revision", SHA)
    assert code == 1 and report["verdict"] == "FAIL"
    failed = [c for c in report["checks"] if not c["passed"]]
    assert [c["name"] for c in failed] == ["deployed-revision"]
    assert failed[0]["failures"] == [f"production serves abcdef1234567, expected {SHA} (after 9 reads of /health)"]
    assert failed[0]["attempts"] == 9 and report["revision_observations"] == ["abcdef1234567"] * 9
    assert "production serves abcdef1234567" in markdown


@pytest.mark.parametrize("served", [None, "not-a-sha"])
def test_missing_or_invalid_served_revision_fails_when_expected(tmp_path, no_revision_env, served):
    no_revision_env.setenv("SMOKE_EXPECTED_REVISION", SHA)
    code, report, _ = _cli(tmp_path, no_revision_env, _site_serving(served))
    assert code == 1 and report["served_revision"] == "unknown"
    assert report["checks"][-1]["failures"] == [f"production serves unknown, expected {SHA} (after 9 reads of /health)"]


@pytest.mark.parametrize("expected", ["", "unknown"])
def test_no_expectation_never_fails(tmp_path, no_revision_env, expected):
    code, report, _ = _cli(tmp_path, no_revision_env, _site_serving("abcdef1"), "--expected-revision", expected)
    assert code == 0 and report["verdict"] == "PASS"
    assert report["served_revision"] == "abcdef1" and report["expected_revision"] is None
    assert all(c["name"] != "deployed-revision" for c in report["checks"])


def test_warn_revision_drift_only_warns(tmp_path, no_revision_env):
    no_revision_env.setenv("SMOKE_WARN_REVISION", SHA)
    code, report, markdown = _cli(tmp_path, no_revision_env, _site_serving("abcdef1"))
    assert code == 0 and report["verdict"] == "PASS"
    assert report["revision_drift"] is True
    assert "WARNING" in markdown and SHA in markdown


def test_warn_revision_match_has_no_drift(tmp_path, no_revision_env):
    code, report, markdown = _cli(tmp_path, no_revision_env, _site_serving(SHA), "--warn-revision", SHA[:8])
    assert code == 0 and report["revision_drift"] is False and "WARNING" not in markdown


def test_served_revision_fetched_once_when_no_check_covers_health():
    site = _site_serving(SHA)
    assert deploy_smoke.fetch_served_revision(BASE, {}, site, delay_s=0, sleep=lambda _s: None) == SHA
    assert site.calls == [f"{BASE}/health"]


@pytest.mark.parametrize("served, expected, match", [
    (SHA, SHA, True), (SHA, SHA[:7].upper(), True), (SHA[:7], SHA, True),
    (SHA, SHA[:6], False), ("unknown", "unknown", False), (SHA, "", False), ("abcdef1", SHA, False),
])
def test_revisions_match(served, expected, match):
    assert deploy_smoke.revisions_match(served, expected) is match


# --- CLI ----------------------------------------------------------------------------

def test_cli_rejects_disallowed_url_with_exit_2(capsys):
    assert deploy_smoke.main(["--base-url", "https://evil.example.com", "--profile", "production"]) == 2
    assert "does not match allowed_host_patterns" in capsys.readouterr().err


def test_cli_rejects_unknown_profile_with_exit_2():
    assert deploy_smoke.main(["--base-url", BASE, "--profile", "nope"]) == 2


def test_cli_writes_evidence_and_exit_code(tmp_path, monkeypatch):
    site = FakeSite(_healthy_site())
    monkeypatch.setattr(deploy_smoke, "make_fetcher", lambda *_a, **_k: site)
    out_json, out_md = tmp_path / "smoke.json", tmp_path / "smoke.md"
    code = deploy_smoke.main(["--base-url", BASE, "--profile", "production", "--retry-delay", "0",
                              "--output-json", str(out_json), "--output-markdown", str(out_md)])
    assert code == 0
    assert json.loads(out_json.read_text())["verdict"] == "PASS"
    assert "PASS" in out_md.read_text()


def test_no_bypass_token_is_ever_sent(local_server):
    # A project-wide protection-bypass token must never reach preview code.
    assert not hasattr(deploy_smoke, "BYPASS_ENV")
    headers = json.loads(make_fetcher(5)(f"{local_server}/echo-headers").body)
    assert not any("bypass" in name.lower() for name in headers)
    assert headers.get("Accept-Encoding") == "identity"


@pytest.mark.parametrize("headers, body, expected", [
    ({"content-length": "10"}, b"0123456789", None),
    ({}, b"x", None),
    ({"content-length": "10", "content-encoding": "br"}, b"x", None),
    ({"content-length": "10"}, b"01234", "incomplete body: received 5 of 10 bytes"),
    ({"content-length": str(deploy_smoke.MAX_BODY_BYTES + 1)}, b"x", "exceeds"),
])
def test_incomplete_body_detection(headers, body, expected):
    result = deploy_smoke._incomplete_body(headers, body)
    assert (result is None) if expected is None else (expected in result)


def test_truncated_asset_fails_spa_shell():
    responses = _healthy_site()
    responses[f"{BASE}/assets/index-abc.js"] = HttpResult(
        200, {"content-type": "text/javascript"}, b"x", 1.0, error="incomplete body: received 1 of 9 bytes")
    assert _failures(_run(FakeSite(responses)))["spa-shell"] == [
        "asset /assets/index-abc.js returned incomplete body: received 1 of 9 bytes"]


# --- real HTTP fetcher (local server) -----------------------------------------------

class _Handler(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        if self.path == "/redirect":
            self.send_response(302)
            self.send_header("Location", "https://elsewhere.example.com/")
            self.end_headers()
            return
        if self.path == "/truncated":
            self.send_response(200)
            self.send_header("Content-Type", "text/javascript")
            self.send_header("Content-Length", "100")
            self.end_headers()
            self.wfile.write(b"partial")
            self.wfile.flush()
            self.close_connection = True
            return
        if self.path == "/echo-headers":
            body = json.dumps(dict(self.headers.items())).encode()
            self.send_response(200)
        elif self.path == "/missing":
            body = b'{"detail":"nope"}'
            self.send_response(404)
        else:
            body = b'{"ok":true}'
            self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("X-Request-ID", "req_local")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_args):
        pass


@pytest.fixture
def local_server():
    server = HTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()
    server.server_close()


def test_fetcher_reads_status_headers_and_body(local_server):
    result = make_fetcher(5)(f"{local_server}/ok")
    assert result.status == 200 and result.error is None
    assert result.headers["x-request-id"] == "req_local"
    assert json.loads(result.body) == {"ok": True}


def test_fetcher_returns_error_statuses_without_raising(local_server):
    result = make_fetcher(5)(f"{local_server}/missing")
    assert result.status == 404 and result.body == b'{"detail":"nope"}'


def test_fetcher_does_not_follow_redirects(local_server):
    result = make_fetcher(5)(f"{local_server}/redirect")
    assert result.status == 302
    assert result.headers["location"] == "https://elsewhere.example.com/"


def test_fetcher_flags_truncated_response(local_server):
    result = make_fetcher(5)(f"{local_server}/truncated")
    assert result.error and ("incomplete" in result.error.lower() or "IncompleteRead" in result.error)


def test_fetcher_reports_connection_errors(local_server):
    port = int(local_server.rsplit(":", 1)[1])
    result = make_fetcher(1)(f"http://127.0.0.1:{port + 1 if port < 65535 else port - 1}/x")
    assert result.status == 0 and result.error


def test_config_path_is_inside_repository():
    assert DEFAULT_CONFIG == Path(deploy_smoke.__file__).resolve().parent.parent / ".qa" / "deploy-smoke.json"


def _site_serving_sequence(*revisions):
    """/health answers each revision in turn, then keeps answering the last one."""
    site = _site_serving(revisions[-1])
    last = site.responses[f"{BASE}/health"]
    site.responses[f"{BASE}/health"] = [
        _json({**HEALTH, "revision": r} if r else dict(HEALTH), headers=SECURITY_HEADERS)
        for r in revisions[:-1]] + [last] * 20
    return site


def test_revision_served_late_passes_after_polling(tmp_path, no_revision_env):
    site = _site_serving_sequence(None, "unknown", SHA)
    code, report, markdown = _cli(tmp_path, no_revision_env, site, "--expected-revision", SHA)
    assert code == 0 and report["verdict"] == "PASS"
    assert report["served_revision"] == SHA
    assert report["revision_observations"] == ["unknown", "unknown", SHA]
    assert "reads: unknown, unknown" in markdown
    assert site.calls.count(f"{BASE}/health") == 3


def test_revision_polls_are_bounded_and_spaced(tmp_path, no_revision_env, monkeypatch):
    sleeps = []
    monkeypatch.setattr(deploy_smoke.time, "sleep", sleeps.append)
    site = _site_serving("abcdef1234567")
    code, report, _ = _cli(tmp_path, no_revision_env, site, "--expected-revision", SHA,
                           "--revision-polls", "3", "--revision-poll-interval", "7")
    assert code == 1 and len(report["revision_observations"]) == 4
    assert site.calls.count(f"{BASE}/health") == 4
    assert sleeps == [7.0, 7.0, 7.0]


def test_no_polling_without_expectation(tmp_path, no_revision_env):
    site = _site_serving("abcdef1")
    code, report, _ = _cli(tmp_path, no_revision_env, site)
    assert code == 0 and report["revision_observations"] == ["abcdef1"]
    assert site.calls.count(f"{BASE}/health") == 1
