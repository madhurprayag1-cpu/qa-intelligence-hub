"""Unit tests for the same-IP rate-limit checks of qa-engine/deploy_smoke.py (W22 SM1).

HTTP is mocked: ``FixedWindowServer`` imitates backend/app/core/rate_limit.py
(fixed window = calendar minute, ``Retry-After`` = whole seconds to the window
end) on a fake clock, so no test sleeps. Acceptance SM-1, SM-3, SM-4, SM-5.
"""

from __future__ import annotations

import email.utils
import json
import math
import re
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

import pytest

import deploy_smoke
from deploy_smoke import (
    DEFAULT_CONFIG,
    HttpResult,
    SmokeConfigError,
    build_report,
    load_profile,
    render_markdown,
    run_rate_limit_check,
)

BASE = "https://qa-intelligence-abc123xyz-qa-intelligence-hub.vercel.app"
T0 = 1_800_000_037.0  # second 37 of a minute: the check must wait for the next boundary
AI_CHECK = {
    "name": "ai-rate-limit-same-ip",
    "method": "GET",
    "paths": ["/ai/providers"],
    "limit": 20,
    "window_seconds": 60,
    "expect_status": 200,
}
QA_PATHS = ["/qa/self-heal/selector", "/qa/regression/impact", "/qa/reporting/release-report"]
QA_CHECK = {
    "name": "qa-post-rate-limit-same-ip",
    "method": "POST",
    "paths": QA_PATHS,
    "json_body": [],
    "limit": 30,
    "window_seconds": 60,
    "expect_status": 422,
}
WORKFLOW = Path(__file__).resolve().parents[2] / ".github" / "workflows" / "post-deploy-smoke.yml"


class FakeClock:
    def __init__(self, now: float = T0) -> None:
        self.now = now
        self.sleeps: List[float] = []

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        assert seconds >= 0
        self.sleeps.append(seconds)
        self.now += seconds


class FixedWindowServer:
    """The API's fixed-window limiter for one client, on the fake clock.

    ``latency`` gives the seconds each request takes (by request number);
    ``skew`` moves the server clock against the runner clock; ``prefill`` adds
    hits from elsewhere to the first window the server sees.
    """

    def __init__(
        self,
        clock: FakeClock,
        limit: int = 20,
        window: int = 60,
        ok_status: int = 200,
        latency: Callable[[int], float] = lambda _n: 0.2,
        skew: float = 0.0,
        prefill: int = 0,
        retry_after: Optional[Callable[[int], Optional[str]]] = None,
        enforce: bool = True,
        fail_at: Optional[Dict[int, int]] = None,
        send_date: bool = True,
    ) -> None:
        self.clock, self.limit, self.window, self.ok_status = clock, limit, window, ok_status
        self.latency, self.skew, self.prefill, self.enforce = latency, skew, prefill, enforce
        self.retry_after = retry_after
        self.fail_at = fail_at or {}
        self.send_date = send_date
        self.counts: Dict[int, int] = {}
        self.calls: List[Tuple[str, str, Optional[bytes], float]] = []

    def __call__(self, url: str, method: str, payload: Optional[bytes]) -> HttpResult:
        number = len(self.calls) + 1
        self.calls.append((url, method, payload, self.clock.now))
        self.clock.now += self.latency(number)
        server_now = self.clock.now + self.skew
        headers = {}
        if self.send_date:
            headers["date"] = email.utils.formatdate(server_now, usegmt=True)
        if number in self.fail_at:
            return HttpResult(self.fail_at[number], headers, b"", 1.0)
        window_start = int(server_now // self.window) * self.window
        if not self.counts and self.prefill:
            self.counts[window_start] = self.prefill
        self.counts[window_start] = self.counts.get(window_start, 0) + 1
        if self.enforce and self.counts[window_start] > self.limit:
            default = str(max(1, math.ceil(window_start + self.window - server_now)))
            value = self.retry_after(number) if self.retry_after else default
            if value is not None:
                headers["retry-after"] = value
            return HttpResult(429, headers, b'{"detail":"Request limit exceeded. Please retry later."}', 1.0)
        return HttpResult(self.ok_status, headers, b"{}", 1.0)


def _run(check, server, clock):
    return run_rate_limit_check(BASE, check, server, clock, clock.sleep)


# --- SM-1 / SM-4: pass -----------------------------------------------------------------------


def test_twenty_pass_then_429_with_retry_after_passes():
    clock = FakeClock()
    server = FixedWindowServer(clock)
    result = _run(AI_CHECK, server, clock)

    assert result.passed and result.failures == []
    assert result.status == 429 and result.attempts == 1
    assert len(server.calls) == 21
    # Waited for the clock boundary: the burst starts 2 s after the next minute.
    first_sent = server.calls[0][3]
    assert first_sent % 60 == pytest.approx(deploy_smoke.RATE_LIMIT_START_OFFSET_S)
    assert first_sent > T0 and clock.sleeps == [pytest.approx(60 - 37 + 2)]
    assert all(method == "GET" and payload is None for _url, method, payload, _t in server.calls)
    assert {url for url, *_ in server.calls} == {f"{BASE}/ai/providers"}
    assert "20x200, 1x429" in result.notes[0] and "Retry-After '54'" in result.notes[0]


def test_no_wait_when_already_just_before_the_start_offset():
    clock = FakeClock(1_800_000_001.0)  # second 1: the start (second 2) of this window is still ahead
    result = _run(AI_CHECK, FixedWindowServer(clock), clock)
    assert result.passed and clock.sleeps == [pytest.approx(1.0)]


# --- SM-4: fail when no 429 ------------------------------------------------------------------


def test_no_429_on_request_21_fails_without_retry():
    clock = FakeClock()
    server = FixedWindowServer(clock, enforce=False)
    result = _run(AI_CHECK, server, clock)

    assert not result.passed and result.attempts == 1
    assert result.status == 200 and len(server.calls) == 21
    assert result.failures == ["request 21 returned 200, expected 429: the 20/window limit was not enforced"]


def test_unexpected_status_stops_the_burst_and_fails():
    clock = FakeClock()
    server = FixedWindowServer(clock, fail_at={3: 403})
    result = _run(AI_CHECK, server, clock)

    assert not result.passed and result.attempts == 1 and len(server.calls) == 3
    assert result.failures == ["request 3 returned 403, expected 200 (or 429 as request 21)"]


# --- SM-1 / SM-4: window roll is INCONCLUSIVE, retried once ----------------------------------


def test_burst_crossing_a_window_boundary_is_retried_in_the_next_window():
    clock = FakeClock()
    # The first burst is slow (3 s per request: 63 s) and runs into the next
    # minute, where the server's count restarts, so request 21 is a 200. That
    # must not count as a fail; the fast second burst then proves the limit.
    server = FixedWindowServer(clock, latency=lambda n: 3.0 if n <= 21 else 0.2)
    result = _run(AI_CHECK, server, clock)

    assert result.passed and result.attempts == 2
    assert result.notes[0].startswith("window 1: INCONCLUSIVE")
    assert result.notes[1].startswith("window 2: PASS")
    second_burst_start = server.calls[21][3]
    assert second_burst_start % 60 == pytest.approx(deploy_smoke.RATE_LIMIT_START_OFFSET_S)


def test_window_roll_cannot_fake_a_pass():
    # A scripted server that answers 20x200 then a 429 no matter when. The
    # first burst is slow and ends in the next minute: even with a 429 last,
    # it proves nothing, so it is INCONCLUSIVE and only the second burst counts.
    clock = FakeClock()
    calls: List[float] = []

    def scripted(url: str, method: str, payload: Optional[bytes]) -> HttpResult:
        calls.append(clock.now)
        clock.now += 3.0 if len(calls) <= 21 else 0.2
        number = (len(calls) - 1) % 21 + 1
        if number == 21:
            return HttpResult(429, {"retry-after": "30"}, b"", 1.0)
        return HttpResult(200, {}, b"{}", 1.0)

    result = run_rate_limit_check(BASE, AI_CHECK, scripted, clock, clock.sleep)
    assert result.passed and result.attempts == 2 and len(calls) == 42
    assert result.notes[0].startswith("window 1: INCONCLUSIVE")
    assert "crossed a window boundary on the runner clock" in result.notes[0]


def test_window_roll_seen_only_in_server_date_headers_is_inconclusive_then_fails():
    # The server clock is 2.5 s behind the runner: the first request lands in the
    # server's previous minute although the runner started at second 2. The
    # Date headers span two minutes, so the burst proves nothing; twice -> fail.
    clock = FakeClock()
    server = FixedWindowServer(clock, skew=-2.5)
    result = _run(AI_CHECK, server, clock)

    assert not result.passed and result.attempts == 2
    assert result.failures[0] == "INCONCLUSIVE in 2 windows"
    assert "the server Date headers span two windows" in result.notes[0]
    # The next burst starts on the counts the skewed server still holds: an
    # early 429, inconclusive again, so the check fails instead of guessing.
    assert result.notes[1].startswith("window 2: INCONCLUSIVE")


def test_bucket_with_earlier_hits_is_inconclusive_then_passes_in_a_fresh_window():
    clock = FakeClock()
    server = FixedWindowServer(clock, prefill=5)
    result = _run(AI_CHECK, server, clock)

    assert result.passed and result.attempts == 2 and result.failures == []
    assert result.notes[0].startswith("window 1: INCONCLUSIVE: 16 GET")
    assert "15x200, 1x429" in result.notes[0]
    assert "429 at request 16 of 21: the bucket already had hits this window" in result.notes[0]
    assert len(server.calls) == 16 + 21  # stopped at the early 429, then a full burst


def test_network_error_is_inconclusive_and_retried():
    clock = FakeClock()
    server = FixedWindowServer(clock, fail_at={4: 0})
    result = _run(AI_CHECK, server, clock)
    assert result.passed and result.attempts == 2 and len(server.calls) == 4 + 21


def test_server_error_twice_fails_as_inconclusive():
    clock = FakeClock()
    server = FixedWindowServer(clock, fail_at={1: 503, 2: 503})
    result = _run(AI_CHECK, server, clock)
    assert not result.passed and result.attempts == 2 and len(server.calls) == 2
    assert result.failures == [
        "INCONCLUSIVE in 2 windows",
        "request 1 failed (status 503): unknown whether it was counted",
    ]


# --- SM-4: missing or invalid Retry-After ---------------------------------------------------


def test_missing_retry_after_fails():
    clock = FakeClock()
    result = _run(AI_CHECK, FixedWindowServer(clock, retry_after=lambda _n: None), clock)
    assert not result.passed and result.attempts == 1
    assert result.failures == ["429 without a valid Retry-After (got None, need 1..60)"]


@pytest.mark.parametrize("value", ["0", "61", "soon", "-1", "1.5", ""])
def test_invalid_retry_after_fails(value):
    clock = FakeClock()
    result = _run(AI_CHECK, FixedWindowServer(clock, retry_after=lambda _n: value), clock)
    assert not result.passed
    assert result.failures[0].startswith("429 without a valid Retry-After")


def test_retry_after_of_one_second_passes():
    clock = FakeClock()
    assert _run(AI_CHECK, FixedWindowServer(clock, retry_after=lambda _n: "1"), clock).passed


# --- SM-1: the limiter's clock (Retry-After) decides a window roll, not the edge Date -------


def _scripted(clock: FakeClock, retry_afters: List[str], dates: Optional[Callable[[int], float]] = None):
    """20x200 then a 429 per burst; Retry-After per burst; Date header per request (optional)."""
    calls: List[float] = []

    def send(url: str, method: str, payload: Optional[bytes]) -> HttpResult:
        calls.append(clock.now)
        clock.now += 0.3
        number = len(calls)
        headers = {}
        if dates:
            headers["date"] = email.utils.formatdate(dates(number), usegmt=True)
        if (number - 1) % 21 == 20:
            headers["retry-after"] = retry_afters[(number - 1) // 21]
            return HttpResult(429, headers, b"", 1.0)
        return HttpResult(200, headers, b"{}", 1.0)

    send.calls = calls  # type: ignore[attr-defined]
    return send


def test_retry_after_showing_a_window_roll_is_inconclusive_then_passes():
    # The burst takes 6.3 s, but Retry-After 58 says the limiter was at most
    # 2-3 s into its window at request 21: the first requests were counted in
    # the previous window, so this 429 proves nothing.
    clock = FakeClock()
    send = _scripted(clock, ["58", "52"])
    result = _run(AI_CHECK, send, clock)
    assert result.passed and result.attempts == 2
    assert "Retry-After 58 puts the limiter at >= 2 s into its window" in result.notes[0]
    assert result.notes[1].startswith("window 2: PASS")


def test_edge_date_headers_do_not_override_a_consistent_retry_after():
    # Live case (run 49848589234): 20x200, then 429 with Retry-After 52 after a
    # 6.3 s burst from second 2, while the edge Date headers spanned two minutes.
    clock = FakeClock()
    send = _scripted(clock, ["52"], dates=lambda n: 1_800_000_059.0 if n == 1 else 1_800_000_062.0 + n * 0.3)
    result = _run(AI_CHECK, send, clock)
    assert result.passed and result.attempts == 1
    assert "Retry-After '52'" in result.notes[0]
    assert "Date headers 08:00:59..08:01:" in result.notes[0]


def test_retry_after_of_a_full_window_is_inconsistent_with_any_burst():
    # Retry-After 60 means request 21 came within 1 s of the window start,
    # which a burst of 21 sequential requests from second 2 cannot do.
    clock = FakeClock()
    result = _run(AI_CHECK, FixedWindowServer(clock, retry_after=lambda _n: "60"), clock)
    assert not result.passed and result.failures[0] == "INCONCLUSIVE in 2 windows"


# --- SM-2: POST burst is write-free by construction ------------------------------------------


def test_post_burst_rotates_paths_and_sends_the_rejected_body():
    clock = FakeClock()
    server = FixedWindowServer(clock, limit=30, ok_status=422)
    result = _run(QA_CHECK, server, clock)

    assert result.passed and len(server.calls) == 31
    assert all(method == "POST" and payload == b"[]" for _url, method, payload, _t in server.calls)
    per_path = {path: sum(url == f"{BASE}{path}" for url, *_ in server.calls) for path in QA_PATHS}
    # Below the production guard's in-process limit of 30 per path, so only the
    # shared limiter can answer request 31 with a 429.
    assert per_path == {QA_PATHS[0]: 11, QA_PATHS[1]: 10, QA_PATHS[2]: 10}
    assert result.url_path == ",".join(QA_PATHS)


def test_post_accepted_by_the_api_stops_at_once_and_fails():
    # A 200 would mean the route handler ran: never send a second request.
    clock = FakeClock()
    server = FixedWindowServer(clock, limit=30, ok_status=200)
    result = _run(QA_CHECK, server, clock)
    assert not result.passed and len(server.calls) == 1
    assert result.failures == ["request 1 returned 200, expected 422 (or 429 as request 31)"]


# --- config ----------------------------------------------------------------------------------


def _config(tmp_path, rate_limit_checks):
    config = json.loads(DEFAULT_CONFIG.read_text(encoding="utf-8"))
    config["profiles"]["production"]["rate_limit_checks"] = rate_limit_checks
    path = tmp_path / "smoke.json"
    path.write_text(json.dumps(config), encoding="utf-8")
    return path


@pytest.mark.parametrize(
    "change, message",
    [
        ({"extra": 1}, "unknown keys"),
        ({"paths": []}, "paths starting with /"),
        ({"paths": ["ai/providers"]}, "paths starting with /"),
        ({"limit": 0}, "limit must be a positive integer"),
        ({"limit": True}, "limit must be a positive integer"),
        ({"window_seconds": "60"}, "window_seconds must be a positive integer"),
        ({"expect_status": 429}, "not 429"),
        ({"method": "DELETE"}, "method must be one of"),
        ({"json_body": {}}, "a GET sends no json_body"),
    ],
)
def test_invalid_get_rate_limit_check_is_rejected(tmp_path, change, message):
    with pytest.raises(SmokeConfigError, match=message):
        load_profile(_config(tmp_path, [{**AI_CHECK, **change}]), "production")


@pytest.mark.parametrize(
    "change, message",
    [
        ({"json_body": None, "drop": "json_body"}, "a POST needs json_body"),
        ({"expect_status": 200}, "a POST must expect a 4xx rejection"),
        ({"expect_status": 500}, "a POST must expect a 4xx rejection"),
    ],
)
def test_post_rate_limit_check_must_be_rejected_by_the_api(tmp_path, change, message):
    check = {**QA_CHECK, **{k: v for k, v in change.items() if k != "drop"}}
    if change.get("drop"):
        check.pop(change["drop"])
    with pytest.raises(SmokeConfigError, match=message):
        load_profile(_config(tmp_path, [check]), "production")


def test_repository_config_matches_the_api_limits_and_guard():
    """The smoke's limits are the API's defaults; POST paths are allowlisted, non-persistent routes."""
    from app.core.production_safety import PUBLIC_READ_ONLY_POST_PATHS
    from app.core.rate_limit import RateLimitSettings

    defaults = RateLimitSettings()
    checks = {c["name"]: c for c in load_profile(DEFAULT_CONFIG, "production")["rate_limit_checks"]}
    assert checks == {AI_CHECK["name"]: AI_CHECK, QA_CHECK["name"]: QA_CHECK}
    assert checks[AI_CHECK["name"]]["limit"] == defaults.ai_per_minute
    assert checks[QA_CHECK["name"]]["limit"] == defaults.qa_post_per_minute
    assert {c["window_seconds"] for c in checks.values()} == {defaults.window_seconds}
    assert set(QA_CHECK["paths"]) <= PUBLIC_READ_ONLY_POST_PATHS
    assert all(p.startswith("/qa/") for p in QA_CHECK["paths"])
    # Rotation keeps every path below the guard's per-path in-process limit.
    from app.core.production_safety import ProductionSafetyMiddleware

    per_path = math.ceil((QA_CHECK["limit"] + 1) / len(QA_CHECK["paths"]))
    assert per_path < ProductionSafetyMiddleware.MAX_REQUESTS_PER_WINDOW


def test_preview_profile_has_no_rate_limit_checks():
    assert load_profile(DEFAULT_CONFIG, "preview")["rate_limit_checks"] == []


# --- SM-3 / SM-5: CLI order, opt-in, report, workflow ----------------------------------------


def _healthy_get_site():
    from test_deploy_smoke import FakeSite, _healthy_site

    return FakeSite(_healthy_site())


def _cli(tmp_path, monkeypatch, *extra):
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
            *extra,
        ]
    )
    return code, json.loads(out_json.read_text()), out_md.read_text()


@pytest.fixture
def clean_env(monkeypatch):
    for name in ("SMOKE_EXPECTED_REVISION", "SMOKE_WARN_REVISION", "SMOKE_RATE_LIMIT_CHECKS"):
        monkeypatch.delenv(name, raising=False)
    return monkeypatch


def test_rate_limit_checks_do_not_run_without_the_flag(tmp_path, clean_env):
    clean_env.setattr(deploy_smoke, "make_fetcher", lambda *_a, **_k: _healthy_get_site())

    def no_sender(*_a, **_k):
        raise AssertionError("rate-limit checks ran without --rate-limit-checks")

    clean_env.setattr(deploy_smoke, "make_sender", no_sender)
    code, report, _md = _cli(tmp_path, clean_env)
    assert code == 0 and all("rate-limit" not in c["name"] for c in report["checks"])


class _Router:
    """One fake client: the bursts go to two fake limiters (one per bucket)."""

    def __init__(self, clock: FakeClock, site, qa_ok_status: int = 422, ai_enforce: bool = True) -> None:
        self.ai = FixedWindowServer(clock, enforce=ai_enforce)
        self.qa = FixedWindowServer(clock, limit=30, ok_status=qa_ok_status)
        self.site = site
        self.site_calls_at_first_burst: Optional[int] = None

    def __call__(self, url: str, method: str, payload: Optional[bytes]) -> HttpResult:
        if self.site_calls_at_first_burst is None:
            self.site_calls_at_first_burst = len(self.site.calls)
        return (self.ai if "/ai/" in url else self.qa)(url, method, payload)


def _patch_rate_limit_run(monkeypatch, clock: FakeClock, **router_kwargs) -> _Router:
    site = _healthy_get_site()
    router = _Router(clock, site, **router_kwargs)
    original = deploy_smoke.run_rate_limit_checks
    monkeypatch.setattr(deploy_smoke, "make_fetcher", lambda *_a, **_k: site)
    monkeypatch.setattr(deploy_smoke, "make_sender", lambda *_a, **_k: router)
    monkeypatch.setattr(
        deploy_smoke,
        "run_rate_limit_checks",
        lambda base_url, checks, send: original(base_url, checks, send, clock, clock.sleep),
    )
    return router


def test_flag_runs_both_checks_last_and_passes(tmp_path, clean_env):
    clock = FakeClock()
    router = _patch_rate_limit_run(clean_env, clock)
    code, report, markdown = _cli(tmp_path, clean_env, "--rate-limit-checks")

    assert code == 0 and report["verdict"] == "PASS"
    names = [c["name"] for c in report["checks"]]
    assert names[-2:] == ["ai-rate-limit-same-ip", "qa-post-rate-limit-same-ip"]
    assert len(router.ai.calls) == 21 and len(router.qa.calls) == 31
    # SM-3: every regular GET check had already run when the first burst request went out.
    assert router.site_calls_at_first_burst == len(router.site.calls) > 0
    assert "ai-rate-limit-same-ip" in markdown and "window 1: PASS" in markdown


def test_env_flag_enables_the_checks_and_a_failure_fails_the_run(tmp_path, clean_env):
    clock = FakeClock()
    router = _patch_rate_limit_run(clean_env, clock, ai_enforce=False)
    clean_env.setenv("SMOKE_RATE_LIMIT_CHECKS", "1")
    code, report, markdown = _cli(tmp_path, clean_env)

    assert code == 1 and report["verdict"] == "FAIL"
    failed = [c for c in report["checks"] if not c["passed"]]
    assert [c["name"] for c in failed] == ["ai-rate-limit-same-ip"]
    assert failed[0]["blocking"] is True
    # The other burst still ran: one failing check does not hide the other.
    assert len(router.qa.calls) == 31
    assert "limit was not enforced" in markdown


def test_report_keeps_rate_limit_notes():
    clock = FakeClock()
    result = _run(AI_CHECK, FixedWindowServer(clock), clock)
    report = build_report(BASE, "production", [result])
    assert report["checks"][0]["notes"] == result.notes
    assert "20x200, 1x429" in render_markdown(report)


def test_workflow_runs_rate_limit_checks_and_stays_pinned():
    text = WORKFLOW.read_text(encoding="utf-8")
    assert 'SMOKE_RATE_LIMIT_CHECKS: "true"' in text
    refs = re.findall(r"uses:\s*([^\s#]+)", text)
    assert refs
    for ref in refs:
        if ref.startswith("./"):
            continue  # reusable workflow in this repository
        assert re.fullmatch(r"[\w.-]+/[\w./-]+@[0-9a-f]{40}", ref), ref
