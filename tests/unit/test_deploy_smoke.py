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
HTML = (
    b"<!doctype html><html><head><title>QA Intelligence Hub</title>"
    b'<script type="module" crossorigin src="/assets/index-abc.js"></script>'
    b'<link rel="stylesheet" crossorigin href="/assets/index-def.css"></head>'
    b'<body><div id="root"></div></body></html>'
)
NOT_FOUND_HTML = b"<!doctype html><html><head><title>Page not found</title></head><body></body></html>"
HEALTH = {
    "status": "healthy",
    "service": "qa-intelligence-hub-api",
    "environment": "production",
    "public_demo_read_only": True,
}
SECURITY_HEADERS = {"x-request-id": "req_1", "x-content-type-options": "nosniff", "x-frame-options": "DENY"}


OPENAPI_PATHS = (
    "/health",
    "/airports",
    "/search/flights",
    "/fintech/defects",
    "/healthcare/practitioners",
    "/telecom/plans",
    "/ecommerce/products",
    "/qa/evidence/latest",
)
DOMAIN_CHECKS = {  # one read-only GET per business domain (airline is db-backed-airports)
    "db-backed-airports": "/airports",
    "fintech-defect-catalog": "/fintech/defects",
    "healthcare-practitioners": "/healthcare/practitioners",
    "telecom-plans": "/telecom/plans",
    "ecommerce-products": "/ecommerce/products",
}


def _json(payload, status=200, headers=None):
    return HttpResult(
        status, {"content-type": "application/json", **(headers or {})}, json.dumps(payload).encode(), 12.0
    )


def _healthy_site():
    return {
        f"{BASE}/health": _json(HEALTH, headers=SECURITY_HEADERS),
        f"{BASE}/": HttpResult(200, {"content-type": "text/html; charset=utf-8"}, HTML, 20.0),
        f"{BASE}/smoke-check/no-such-page": HttpResult(404, {"content-type": "text/html"}, NOT_FOUND_HTML, 20.0),
        f"{BASE}/assets/index-abc.js": HttpResult(200, {"content-type": "text/javascript"}, b"x", 5.0),
        f"{BASE}/assets/index-def.css": HttpResult(200, {"content-type": "text/css"}, b"x", 5.0),
        f"{BASE}/fonts/Inter-Regular.woff2": HttpResult(
            200, {"content-type": "font/woff2", "cache-control": "public, max-age=604800"}, b"x", 5.0
        ),
        f"{BASE}/airports": _json([{"code": "AMS", "name": "Schiphol", "city": "Amsterdam", "country": "Netherlands"}]),
        f"{BASE}/fintech/defects": _json([{"id": "FIN-001", "code": "OVERDRAFT_RACE", "name": "Race"}]),
        f"{BASE}/healthcare/practitioners": _json(
            [{"id": "Practitioner/DR-1", "name": "Dr. A", "specialty": "Cardiology"}]
        ),
        f"{BASE}/telecom/plans": _json([{"plan_id": "PLAN-1", "name": "5G", "monthly_fee": 10.0}]),
        f"{BASE}/ecommerce/products": _json([{"sku": "SKU-ECOM-1001", "name": "Mouse", "price": 9.5}]),
        f"{BASE}/qa/evidence/latest?limit=1": _json(
            {"run_id": "RUN-CI-1", "total_tests": 661, "filtered_count": 1, "records": [{}]}
        ),
        f"{BASE}/openapi.json": _json({"paths": {p: {} for p in OPENAPI_PATHS}}),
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
    return run_checks(BASE, checks or _production_checks(), site, attempts=attempts, delay_s=0, sleep=lambda _s: None)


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


@pytest.mark.parametrize(
    "config, message",
    [
        ({"schema_version": 2, "profiles": {}}, "schema_version"),
        ({"schema_version": 1, "allowed_host_patterns": ["x\\.vercel\\.app"], "profiles": {}}, "unknown profile"),
        (
            {"schema_version": 1, "allowed_host_patterns": ["x\\.vercel\\.app"], "profiles": {"p": {"checks": []}}},
            "no checks",
        ),
        (
            {
                "schema_version": 1,
                "allowed_host_patterns": ["x\\.vercel\\.app"],
                "profiles": {"p": {"checks": [{"name": "a", "path": "/", "typo": 1}]}},
            },
            "unknown keys",
        ),
        (
            {
                "schema_version": 1,
                "allowed_host_patterns": ["x\\.vercel\\.app"],
                "profiles": {"p": {"checks": [{"name": "a", "path": "health"}]}},
            },
            "path starting with /",
        ),
        ({"schema_version": 1, "profiles": {"p": {"checks": [{"name": "a", "path": "/"}]}}}, "allowed_host_patterns"),
        (
            {
                "schema_version": 1,
                "allowed_host_patterns": ["("],
                "profiles": {"p": {"checks": [{"name": "a", "path": "/"}]}},
            },
            "invalid allowed_host_patterns",
        ),
    ],
)
def test_invalid_config_is_rejected(tmp_path, config, message):
    path = tmp_path / "smoke.json"
    path.write_text(json.dumps(config), encoding="utf-8")
    with pytest.raises(SmokeConfigError, match=message):
        load_profile(path, "p")


# --- URL safety (SSRF guard) -------------------------------------------------

PATTERNS = load_profile(DEFAULT_CONFIG, "production")["allowed_host_patterns"]


@pytest.mark.parametrize(
    "url",
    [
        "https://qa-intelligence-hub-flax.vercel.app",
        "https://qa-intelligence-1x2uefdcq-qa-intelligence-hub.vercel.app",
        "https://qa-intelligence-hub-git-claude-proje-0cfae5-qa-intelligence-hub.vercel.app",
    ],
)
def test_project_hosts_are_allowed(url):
    assert validate_base_url(url + "/some/path", PATTERNS) == url


@pytest.mark.parametrize(
    "url",
    [
        "http://qa-intelligence-hub-flax.vercel.app",  # not https
        "https://evil.example.com",  # foreign host
        "https://attacker.vercel.app",  # other *.vercel.app deployment
        "https://qa-intelligence-1x2uefdcq-other-team.vercel.app",  # other team scope
        "https://qa-intelligence-hub-flax.vercel.app.evil.com",  # suffix trick
        "https://xqa-intelligence-hub-flax.vercel.app",  # prefix trick (full match)
        "https://qa-intelligence-hub-flax.vercel.app:8443",  # port
        "https://user:pw@qa-intelligence-hub-flax.vercel.app",  # credentials
        "https://qa-intelligence-hub-flax.vercel.app/?next=http://x",  # query
        "https://169.254.169.254",  # metadata IP
    ],
)
def test_disallowed_urls_are_rejected(url):
    with pytest.raises(SmokeConfigError):
        validate_base_url(url, PATTERNS)


# --- checks -------------------------------------------------------------------


def test_healthy_deployment_passes_every_check():
    results = _run(FakeSite(_healthy_site()))
    assert _failures(results) == {}
    assert all(r.attempts == 1 for r in results)


def test_unknown_path_must_be_a_real_404():
    """S29: production smoke fails if an unknown path is a soft 404 (SPA shell with 200)."""
    check = next(c for c in _production_checks() if c["name"] == "unknown-path-404")
    assert check["expect_status"] == 404
    site = _healthy_site()
    site[f"{BASE}{check['path']}"] = HttpResult(200, {"content-type": "text/html"}, HTML, 20.0)
    assert _failures(_run(FakeSite(site))) == {"unknown-path-404": ["status 200, expected 404"]}


def test_unknown_path_check_is_blocking():
    """S29 is live on production (Post-Deploy Smoke jobs 153900701809 and 153908325469:
    unknown-path-404 -> 404, pass), so a soft 404 now fails the run instead of warning."""
    check = next(c for c in _production_checks() if c["name"] == "unknown-path-404")
    assert check.get("blocking", True) is True
    site = _healthy_site()
    site[f"{BASE}{check['path']}"] = HttpResult(200, {"content-type": "text/html"}, HTML, 20.0)
    report = build_report(BASE, "production", _run(FakeSite(site)))
    assert report["verdict"] == "FAIL"
    assert report["summary"]["failed"] == 1 and report["summary"]["warnings"] == 0
    markdown = render_markdown(report)
    assert "non-blocking" not in markdown


def test_only_the_cache_header_check_is_non_blocking():
    assert [c["name"] for c in _production_checks() if c.get("blocking", True) is False] == ["font-cache-header"]


def test_font_cache_check_expects_the_vercel_json_value_and_only_warns():
    check = next(c for c in _production_checks() if c["name"] == "font-cache-header")
    config = json.loads((Path(__file__).resolve().parents[2] / "vercel.json").read_text())
    rule = next(b for b in config["headers"] if b["source"] == "/fonts/(.*)")
    assert check["headers_equal"] == {"cache-control": rule["headers"][0]["value"]}
    assert (Path(__file__).resolve().parents[2] / "frontend" / "public" / check["path"].lstrip("/")).is_file()

    site = _healthy_site()
    site[f"{BASE}{check['path']}"] = HttpResult(200, {"content-type": "font/woff2"}, b"x", 5.0)
    report = build_report(BASE, "production", _run(FakeSite(site)))
    assert report["verdict"] == "PASS"
    assert report["summary"]["failed"] == 0 and report["summary"]["warnings"] == 1


def _with_non_blocking_404():
    """Production checks with the 404 check marked "blocking": false, to keep the
    warning path covered now that no repository check uses it."""
    return [dict(c, blocking=False) if c["name"] == "unknown-path-404" else c for c in _production_checks()]


def test_failing_non_blocking_check_is_a_warning():
    site = _healthy_site()
    site[f"{BASE}/smoke-check/no-such-page"] = HttpResult(200, {"content-type": "text/html"}, HTML, 20.0)
    report = build_report(BASE, "production", _run(FakeSite(site), checks=_with_non_blocking_404()))
    assert report["verdict"] == "PASS"
    assert report["summary"]["failed"] == 0 and report["summary"]["warnings"] == 1
    markdown = render_markdown(report)
    assert "1 non-blocking warning(s)" in markdown
    assert "warning (non-blocking): status 200, expected 404" in markdown


def test_non_blocking_flag_must_be_a_boolean(tmp_path):
    path = tmp_path / "smoke.json"
    path.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "allowed_host_patterns": ["x"],
                "profiles": {"p": {"checks": [{"name": "a", "path": "/", "blocking": "no"}]}},
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(SmokeConfigError, match="blocking must be true or false"):
        load_profile(path, "p")


def test_blocking_failure_still_fails_next_to_a_warning():
    site = _healthy_site()
    site[f"{BASE}/smoke-check/no-such-page"] = HttpResult(200, {"content-type": "text/html"}, HTML, 20.0)
    site[f"{BASE}/airports"] = _json([])
    report = build_report(BASE, "production", _run(FakeSite(site), checks=_with_non_blocking_404()))
    assert report["verdict"] == "FAIL"
    assert report["summary"]["failed"] == 1 and report["summary"]["warnings"] == 1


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
    responses[f"{BASE}/"] = HttpResult(
        200, {"content-type": "text/html"}, b'<title>QA Intelligence Hub</title><div id="root"></div>', 1.0
    )
    assert "references no" in _failures(_run(FakeSite(responses)))["spa-shell"][0]


def test_asset_served_as_spa_fallback_html_fails():
    # A missing bundle can fall through to the /(.*) -> /index.html rewrite.
    responses = _healthy_site()
    responses[f"{BASE}/assets/index-abc.js"] = HttpResult(200, {"content-type": "text/html; charset=utf-8"}, HTML, 1.0)
    failures = _failures(_run(FakeSite(responses)))["spa-shell"]
    assert len(failures) == 1 and "served as 'text/html; charset=utf-8'" in failures[0]


def test_css_asset_with_wrong_content_type_fails():
    responses = _healthy_site()
    responses[f"{BASE}/assets/index-def.css"] = HttpResult(200, {}, b"x", 1.0)
    assert "no content-type" in _failures(_run(FakeSite(responses)))["spa-shell"][0]


@pytest.mark.parametrize(
    "path, check",
    [
        ("/health", "api-health"),
        ("/airports", "db-backed-airports"),
        ("/openapi.json", "openapi-contract"),
    ],
)
def test_json_null_body_fails_asserted_checks(path, check):
    responses = _healthy_site()
    headers = SECURITY_HEADERS if path == "/health" else {}
    responses[f"{BASE}{path}"] = HttpResult(200, {"content-type": "application/json", **headers}, b"null", 1.0)
    assert "JSON body is null" in _failures(_run(FakeSite(responses)))[check]


def test_unhealthy_and_writable_production_fails():
    responses = _healthy_site()
    responses[f"{BASE}/health"] = _json(
        {**HEALTH, "status": "degraded", "public_demo_read_only": False}, headers=SECURITY_HEADERS
    )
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
    assert _failures(_run(FakeSite(responses)))["db-backed-airports"] == ["expected a JSON list with >= 1 items, got 0"]


def test_airport_item_missing_keys_fails():
    responses = _healthy_site()
    responses[f"{BASE}/airports"] = _json([{"code": "AMS"}])
    assert "missing keys" in _failures(_run(FakeSite(responses)))["db-backed-airports"][0]


def test_openapi_missing_path_fails():
    responses = _healthy_site()
    responses[f"{BASE}/openapi.json"] = _json({"paths": {"/health": {}}})
    assert _failures(_run(FakeSite(responses)))["openapi-contract"] == [
        f"OpenAPI paths missing {list(OPENAPI_PATHS[1:])}"
    ]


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
    total = len(_production_checks())
    assert report["summary"] == {"total": total, "passed": total - 1, "failed": 1, "warnings": 0}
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
    code = deploy_smoke.main(
        [
            "--base-url",
            BASE,
            "--profile",
            "production",
            "--retry-delay",
            "0",
            "--revision-poll-interval",
            "0",
            "--output-json",
            str(out_json),
            "--output-markdown",
            str(out_md),
            *extra,
        ]
    )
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
    # Read once before the checks (gate), once by the api-health check, which
    # also provides the final revision: no extra request after the checks.
    assert site.calls.count(f"{BASE}/health") == 2
    assert site.calls[0] == f"{BASE}/health"
    assert report["revision_observations"] == [SHA, SHA]


@pytest.mark.parametrize("served, expected", [(SHA, SHA[:7]), (SHA[:12], SHA)])
def test_short_sha_prefix_matches(tmp_path, no_revision_env, served, expected):
    code, report, _ = _cli(tmp_path, no_revision_env, _site_serving(served), "--expected-revision", expected)
    assert code == 0 and report["verdict"] == "PASS"


def test_revision_mismatch_fails(tmp_path, no_revision_env):
    code, report, markdown = _cli(tmp_path, no_revision_env, _site_serving("abcdef1234567"), "--expected-revision", SHA)
    assert code == 1 and report["verdict"] == "FAIL"
    failed = [c for c in report["checks"] if not c["passed"]]
    assert [c["name"] for c in failed] == ["deployed-revision"]
    # 1 read + 8 polls before the checks, then the api-health check's own read.
    assert failed[0]["failures"] == [f"production serves abcdef1234567, expected {SHA} (after 10 reads of /health)"]
    assert failed[0]["attempts"] == 10 and report["revision_observations"] == ["abcdef1234567"] * 10
    assert "production serves abcdef1234567" in markdown


@pytest.mark.parametrize("served", [None, "not-a-sha"])
def test_missing_or_invalid_served_revision_fails_when_expected(tmp_path, no_revision_env, served):
    no_revision_env.setenv("SMOKE_EXPECTED_REVISION", SHA)
    code, report, _ = _cli(tmp_path, no_revision_env, _site_serving(served))
    assert code == 1 and report["served_revision"] == "unknown"
    assert report["checks"][-1]["failures"] == [
        f"production serves unknown, expected {SHA} (after 10 reads of /health)"
    ]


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


@pytest.mark.parametrize(
    "served, expected, match",
    [
        (SHA, SHA, True),
        (SHA, SHA[:7].upper(), True),
        (SHA[:7], SHA, True),
        (SHA, SHA[:6], False),
        ("unknown", "unknown", False),
        (SHA, "", False),
        ("abcdef1", SHA, False),
    ],
)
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
    code = deploy_smoke.main(
        [
            "--base-url",
            BASE,
            "--profile",
            "production",
            "--retry-delay",
            "0",
            "--output-json",
            str(out_json),
            "--output-markdown",
            str(out_md),
        ]
    )
    assert code == 0
    assert json.loads(out_json.read_text())["verdict"] == "PASS"
    assert "PASS" in out_md.read_text()


def test_no_bypass_token_is_ever_sent(local_server):
    # A project-wide protection-bypass token must never reach preview code.
    assert not hasattr(deploy_smoke, "BYPASS_ENV")
    headers = json.loads(make_fetcher(5)(f"{local_server}/echo-headers").body)
    assert not any("bypass" in name.lower() for name in headers)
    assert headers.get("Accept-Encoding") == "identity"


@pytest.mark.parametrize(
    "headers, body, expected",
    [
        ({"content-length": "10"}, b"0123456789", None),
        ({}, b"x", None),
        ({"content-length": "10", "content-encoding": "br"}, b"x", None),
        ({"content-length": "10"}, b"01234", "incomplete body: received 5 of 10 bytes"),
        ({"content-length": str(deploy_smoke.MAX_BODY_BYTES + 1)}, b"x", "exceeds"),
    ],
)
def test_incomplete_body_detection(headers, body, expected):
    result = deploy_smoke._incomplete_body(headers, body)
    assert (result is None) if expected is None else (expected in result)


def test_truncated_asset_fails_spa_shell():
    responses = _healthy_site()
    responses[f"{BASE}/assets/index-abc.js"] = HttpResult(
        200, {"content-type": "text/javascript"}, b"x", 1.0, error="incomplete body: received 1 of 9 bytes"
    )
    assert _failures(_run(FakeSite(responses)))["spa-shell"] == [
        "asset /assets/index-abc.js returned incomplete body: received 1 of 9 bytes"
    ]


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
        _json({**HEALTH, "revision": r} if r else dict(HEALTH), headers=SECURITY_HEADERS) for r in revisions[:-1]
    ] + [last] * 20
    return site


def test_revision_served_late_passes_after_polling(tmp_path, no_revision_env):
    site = _site_serving_sequence(None, "unknown", SHA)
    code, report, markdown = _cli(tmp_path, no_revision_env, site, "--expected-revision", SHA)
    assert code == 0 and report["verdict"] == "PASS"
    assert report["served_revision"] == SHA
    assert report["revision_observations"] == ["unknown", "unknown", SHA, SHA]
    assert "reads: unknown, unknown" in markdown
    assert site.calls.count(f"{BASE}/health") == 4


def test_revision_polls_are_bounded_and_spaced(tmp_path, no_revision_env, monkeypatch):
    sleeps = []
    monkeypatch.setattr(deploy_smoke.time, "sleep", sleeps.append)
    site = _site_serving("abcdef1234567")
    code, report, _ = _cli(
        tmp_path,
        no_revision_env,
        site,
        "--expected-revision",
        SHA,
        "--revision-polls",
        "3",
        "--revision-poll-interval",
        "7",
    )
    assert code == 1 and len(report["revision_observations"]) == 5
    assert site.calls.count(f"{BASE}/health") == 5
    assert sleeps == [7.0, 7.0, 7.0]


def test_no_polling_without_expectation(tmp_path, no_revision_env):
    site = _site_serving("abcdef1")
    code, report, _ = _cli(tmp_path, no_revision_env, site)
    assert code == 0 and report["revision_observations"] == ["abcdef1"]
    assert site.calls.count(f"{BASE}/health") == 1


# --- revision gate runs BEFORE the checks (P1-8) ------------------------------------------

OLD_SHA = "fedcba9876543210fedcba9876543210fedcba98"


def test_checks_wait_for_expected_revision_before_running(tmp_path, no_revision_env):
    # The alias still serves the previous build for two reads after promotion.
    site = _site_serving_sequence(OLD_SHA, OLD_SHA, SHA)
    code, report, _ = _cli(tmp_path, no_revision_env, site, "--expected-revision", SHA)
    assert code == 0 and report["verdict"] == "PASS"
    health_reads = [i for i, url in enumerate(site.calls) if url == f"{BASE}/health"]
    first_other = next(i for i, url in enumerate(site.calls) if url != f"{BASE}/health")
    # Every non-/health check ran only after /health served the expected SHA (3rd read).
    assert first_other > health_reads[2]
    assert report["revision_observations"] == [OLD_SHA, OLD_SHA, SHA, SHA]


def test_old_build_answering_during_checks_fails(tmp_path, no_revision_env):
    # The gate read sees the new build, but the checks are served by the old one.
    site = _site_serving_sequence(SHA, OLD_SHA)
    code, report, markdown = _cli(tmp_path, no_revision_env, site, "--expected-revision", SHA)
    assert code == 1 and report["verdict"] == "FAIL"
    assert report["served_revision"] == OLD_SHA
    assert report["checks"][-1]["name"] == "deployed-revision"
    assert report["checks"][-1]["failures"] == [
        f"production serves {OLD_SHA}, expected {SHA} (after 2 reads of /health)"
    ]


def test_without_expectation_checks_run_first_and_health_is_read_once(tmp_path, no_revision_env):
    site = _site_serving(SHA)
    code, report, _ = _cli(tmp_path, no_revision_env, site)
    assert code == 0 and site.calls[0] == f"{BASE}/health" and site.calls.count(f"{BASE}/health") == 1


# --- one read-only GET per domain + evidence ------------------------------------------------


def test_production_profile_has_one_check_per_domain_and_an_evidence_check():
    by_name = {c["name"]: c for c in _production_checks()}
    for name, path in DOMAIN_CHECKS.items():
        assert by_name[name]["path"] == path
        assert by_name[name]["json_list_min_items"] >= 1 and by_name[name]["json_item_keys"]
    assert by_name["evidence-latest"]["path"].startswith("/qa/evidence/latest")
    assert by_name["evidence-latest"]["json_min_values"] == {"total_tests": 1, "filtered_count": 1}


def test_smoke_api_paths_are_public_reads_in_production():
    """No smoke path may hit a GET the production guard hides (it would 404 by design)."""
    from app.core.production_safety import _SENSITIVE_GET_PATTERNS

    for check in _production_checks():
        path = check["path"].split("?", 1)[0]
        assert not any(p.fullmatch(path) for p in _SENSITIVE_GET_PATTERNS), path


def test_smoke_api_paths_are_rewritten_to_the_api_function():
    """Each API path must reach api/index.py, not fall through to the SPA index.html."""
    import re as _re

    vercel = json.loads((Path(deploy_smoke.__file__).resolve().parent.parent / "vercel.json").read_text())
    api_sources = [r["source"] for r in vercel["rewrites"] if r.get("destination") == "/api/index.py"]
    for name, path in {**DOMAIN_CHECKS, "evidence-latest": "/qa/evidence/latest"}.items():
        assert any(_re.fullmatch(src, path) for src in api_sources), (name, path)


@pytest.mark.parametrize("name", list(DOMAIN_CHECKS))
def test_empty_domain_catalog_fails(name):
    responses = _healthy_site()
    responses[f"{BASE}{DOMAIN_CHECKS[name]}"] = _json([])
    assert "expected a JSON list with >= 1 items, got 0" in _failures(_run(FakeSite(responses)))[name][0]


@pytest.mark.parametrize("name", list(DOMAIN_CHECKS))
def test_domain_item_missing_keys_fails(name):
    responses = _healthy_site()
    responses[f"{BASE}{DOMAIN_CHECKS[name]}"] = _json([{"unexpected": 1}])
    assert "missing keys" in _failures(_run(FakeSite(responses)))[name][0]


@pytest.mark.parametrize("name", list(DOMAIN_CHECKS))
def test_domain_route_hidden_in_production_fails(name):
    responses = _healthy_site()
    responses[f"{BASE}{DOMAIN_CHECKS[name]}"] = _json({"detail": "Not found"}, status=404)
    assert _failures(_run(FakeSite(responses)))[name] == ["status 404, expected 200"]


@pytest.mark.parametrize(
    "payload, failure",
    [
        (
            {"run_id": "NONE", "total_tests": 0, "filtered_count": 0, "records": []},
            "json 'total_tests' expected a number >= 1, got 0",
        ),
        (
            {"run_id": "RUN-1", "total_tests": 10, "filtered_count": 0, "records": []},
            "json 'filtered_count' expected a number >= 1, got 0",
        ),
        (
            {"run_id": "RUN-1", "total_tests": True, "filtered_count": 1},
            "json 'total_tests' expected a number >= 1, got True",
        ),
        (
            {"run_id": "RUN-1", "total_tests": "661", "filtered_count": 1},
            "json 'total_tests' expected a number >= 1, got '661'",
        ),
        ([1, 2], "json 'total_tests' expected a number >= 1, got None"),
    ],
)
def test_evidence_without_data_fails(payload, failure):
    responses = _healthy_site()
    responses[f"{BASE}/qa/evidence/latest?limit=1"] = _json(payload)
    assert failure in _failures(_run(FakeSite(responses)))["evidence-latest"]


# --- workflow wiring (text checks: CI's backend job has no PyYAML) ----------------------------

WORKFLOW = Path(deploy_smoke.__file__).resolve().parent.parent / ".github" / "workflows" / "post-deploy-smoke.yml"


def test_workflow_accepts_expected_revision_from_dispatches():
    text = WORKFLOW.read_text(encoding="utf-8")
    assert "  repository_dispatch:\n    types: [post-deploy-smoke]\n" in text
    assert "      expected_revision:\n" in text  # workflow_dispatch input
    # Existing triggers keep working.
    for trigger in ("  deployment_status:\n", "  schedule:\n", "  pull_request:\n", "  workflow_dispatch:\n"):
        assert trigger in text
    # The dispatch payload must be a full SHA; the manual input 7-40 hex.
    assert "grep -Eqx '[0-9a-f]{40}'" in text and "grep -Eqx '[0-9a-f]{7,40}'" in text
    assert "SMOKE_EXPECTED_REVISION: ${{ steps.target.outputs.expected_revision }}" in text


def test_dispatch_payload_reaches_the_shell_only_through_env():
    for line in WORKFLOW.read_text(encoding="utf-8").splitlines():
        if "client_payload" in line and "${{" in line:
            assert line.strip().startswith(("DISPATCH_EXPECTED_REVISION:", "group:")), line
        if "inputs.expected_revision" in line:
            assert line.strip().startswith(("INPUT_EXPECTED_REVISION:", "group:")), line


def test_workflow_permissions_stay_read_only():
    text = WORKFLOW.read_text(encoding="utf-8")
    assert "permissions:\n  contents: read\n" in text
    assert text.count("issues: write") == 1  # alert job only


PROMOTED_SHA = "5612472" + "a" * 33
MERGED_SHA = "b" * 40


def _resolve_target_script() -> str:
    """The `Resolve target` step's shell, cut from the workflow text (no PyYAML in CI)."""
    lines = WORKFLOW.read_text(encoding="utf-8").splitlines()
    start = lines.index("      - name: Resolve target")
    run = next(i for i in range(start, len(lines)) if lines[i] == "        run: |")
    body = []
    for line in lines[run + 1 :]:
        if line.strip() and not line.startswith(" " * 10):
            break
        body.append(line[10:])
    return "\n".join(body) + "\n"


def _resolve_target(tmp_path, **env) -> dict:
    import os
    import shutil
    import subprocess

    bash = shutil.which("bash")
    assert bash, "bash is needed to run the workflow step"
    output = tmp_path / "github_output"
    output.write_text("", encoding="utf-8")
    full_env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "GITHUB_OUTPUT": str(output),
        "PRODUCTION_URL": "https://qa-intelligence-hub-flax.vercel.app",
        "GITHUB_SHA": MERGED_SHA,
        "DEPLOY_SHA": "",
        "INPUT_URL": "",
        "INPUT_PROFILE": "",
        "INPUT_EXPECTED_REVISION": "",
        "DISPATCH_EXPECTED_REVISION": "",
        **env,
    }
    subprocess.run(
        [bash, "-c", _resolve_target_script()], env=full_env, check=True, capture_output=True, text=True, timeout=30
    )
    return dict(line.split("=", 1) for line in output.read_text(encoding="utf-8").splitlines())


def test_main_merge_deployment_only_warns_on_revision_drift(tmp_path):
    # Every merge to main builds a Production-target deployment, but the
    # production domain is only promoted at 8 PM: it still serves the last
    # promoted build. That is drift (a warning), never a failure.
    out = _resolve_target(tmp_path, EVENT_NAME="deployment_status", DEPLOY_SHA=MERGED_SHA)
    assert out["url"] == "https://qa-intelligence-hub-flax.vercel.app"
    assert out["profile"] == "production" and out["environment"] == "production"
    assert out["expected_revision"] == ""
    assert out["warn_revision"] == MERGED_SHA


def test_promotion_gate_still_asserts_the_promoted_revision(tmp_path):
    out = _resolve_target(tmp_path, EVENT_NAME="repository_dispatch", DISPATCH_EXPECTED_REVISION=PROMOTED_SHA)
    assert out["expected_revision"] == PROMOTED_SHA
    assert out["warn_revision"] == ""


def test_scheduled_run_only_warns_on_drift(tmp_path):
    out = _resolve_target(tmp_path, EVENT_NAME="schedule")
    assert out["expected_revision"] == "" and out["warn_revision"] == MERGED_SHA


def test_main_merge_run_passes_while_production_serves_the_promoted_build(tmp_path, no_revision_env):
    # The `Resolve target` outputs for a main-merge deployment, fed to the
    # smoke exactly as the next step does (SMOKE_* env): production still
    # serves the last promoted build, so the run warns and passes.
    out = _resolve_target(tmp_path, EVENT_NAME="deployment_status", DEPLOY_SHA=MERGED_SHA)
    no_revision_env.setenv("SMOKE_EXPECTED_REVISION", out["expected_revision"])
    no_revision_env.setenv("SMOKE_WARN_REVISION", out["warn_revision"])
    code, report, markdown = _cli(tmp_path, no_revision_env, _site_serving(PROMOTED_SHA[:7]))
    assert code == 0 and report["verdict"] == "PASS"
    assert report["revision_drift"] is True
    assert all(c["name"] != "deployed-revision" for c in report["checks"])
    assert "revision drift; does not fail the run" in markdown
