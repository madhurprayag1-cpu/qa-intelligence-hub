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
import subprocess
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

import pytest

import deploy_smoke
from deploy_smoke import (
    DEFAULT_CONFIG,
    HttpResult,
    SmokeConfigError,
    build_report,
    git_includes,
    load_profile,
    rate_limit_gate,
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
    "settings": {"limit": "RATE_LIMIT_AI_PER_MINUTE", "window_seconds": "RATE_LIMIT_WINDOW_SECONDS"},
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
    "settings": {"limit": "RATE_LIMIT_QA_POST_PER_MINUTE", "window_seconds": "RATE_LIMIT_WINDOW_SECONDS"},
    "expect_status": 422,
}
LIMITER_SHA = "d57f04d58cc443aaf0eca9e9fcf652bcf2402302"  # W21 #251: added backend/app/core/rate_limit.py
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
    assert result.failures[0] == "request 21 returned 200, expected 429: the 20/window limit was not enforced"
    assert len(result.failures) == 2
    _assert_names_config(result.failures[1], AI_CHECK)
    assert result.failures[1].startswith("either the limiter is off or production allows more than 20 per 60 s")


def _assert_names_config(message: str, check) -> None:
    """A limit mismatch message names the config entry and the API settings it must equal."""
    assert f"rate_limit_checks entry {check['name']!r} in .qa/deploy-smoke.json" in message
    assert check["settings"]["limit"] in message and "RATE_LIMIT_WINDOW_SECONDS" in message
    assert "if production overrides those settings, set the entry to the same values" in message


# --- review thread 1: production overrides RATE_LIMIT_* --------------------------------------


def test_lower_production_limit_fails_with_a_limit_mismatch_naming_the_config():
    # Production sets RATE_LIMIT_AI_PER_MINUTE=10: the first 429 is request 11
    # in two fresh windows. That is not leftover hits, it is a config mismatch.
    clock = FakeClock()
    server = FixedWindowServer(clock, limit=10)
    result = _run(AI_CHECK, server, clock)

    assert not result.passed and result.attempts == 2 and len(server.calls) == 11 + 11
    assert result.failures[0] == (
        "limit mismatch: the first 429 came at request 11 in 2 fresh windows, expected at request 21: "
        "production allows 10 per 60 s, not 20"
    )
    _assert_names_config(result.failures[1], AI_CHECK)


def test_lower_production_post_limit_names_the_post_setting():
    clock = FakeClock()
    server = FixedWindowServer(clock, limit=12, ok_status=422)
    result = _run(QA_CHECK, server, clock)
    assert not result.passed and "production allows 12 per 60 s, not 30" in result.failures[0]
    _assert_names_config(result.failures[1], QA_CHECK)
    assert "RATE_LIMIT_QA_POST_PER_MINUTE" in result.failures[1]


def test_higher_production_limit_fails_and_names_the_config():
    # RATE_LIMIT_AI_PER_MINUTE=50: request 21 is a 200, never a false pass.
    clock = FakeClock()
    server = FixedWindowServer(clock, limit=50)
    result = _run(AI_CHECK, server, clock)
    assert not result.passed and result.attempts == 1 and len(server.calls) == 21
    assert "production allows more than 20 per 60 s" in result.failures[1]
    _assert_names_config(result.failures[1], AI_CHECK)


def test_longer_production_window_fails_with_retry_after_and_names_the_config():
    # RATE_LIMIT_WINDOW_SECONDS=120 and a burst at the start of a 120 s window:
    # Retry-After ~114 is above the configured 60 s window.
    clock = FakeClock(1_800_000_090.0)  # next minute 1_800_000_120 is also a 120 s boundary
    server = FixedWindowServer(clock, window=120)
    result = _run(AI_CHECK, server, clock)
    assert not result.passed and result.failures[0].startswith("429 without a valid Retry-After (got '11")
    assert result.failures[1].startswith("a Retry-After above 60 s means a longer window in production")
    _assert_names_config(result.failures[1], AI_CHECK)


def test_early_429s_at_different_positions_stay_inconclusive_with_a_config_hint():
    # Leftover hits in the first window (prefill) and a lower limit: positions
    # differ, so no mismatch is claimed, but the hint names the config.
    clock = FakeClock()
    server = FixedWindowServer(clock, limit=10, prefill=5)
    result = _run(AI_CHECK, server, clock)
    assert not result.passed and result.failures[0] == "INCONCLUSIVE in 2 windows"
    assert result.failures[-1].startswith("if production enforces a lower limit, the expected values come from")
    _assert_names_config(result.failures[-1], AI_CHECK)


def test_matching_limits_have_no_config_hint():
    clock = FakeClock()
    result = _run(AI_CHECK, FixedWindowServer(clock), clock)
    assert result.passed and not any("deploy-smoke.json" in n for n in result.notes)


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
            # Whole seconds to the end of the minute the 429 is answered in.
            return HttpResult(429, {"retry-after": str(math.ceil(60 - clock.now % 60))}, b"", 1.0)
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


def test_retry_after_of_one_second_passes_when_the_429_comes_at_the_window_end():
    # Lower bound of the valid range: a slow burst (2.7 s per request) ends at
    # second 58.7, 0.3 s inside the end margin, so 1 s left is consistent.
    clock = FakeClock()
    result = _run(AI_CHECK, FixedWindowServer(clock, latency=lambda _n: 2.7, retry_after=lambda _n: "1"), clock)
    assert result.passed and result.attempts == 1, result.failures


def test_retry_after_of_one_second_early_in_the_window_is_a_window_mismatch():
    # The same header value at second 6.2 of the window cannot come from a 60 s window.
    clock = FakeClock()
    result = _run(AI_CHECK, FixedWindowServer(clock, retry_after=lambda _n: "1"), clock)
    assert not result.passed and result.failures[0].startswith("window mismatch")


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


# --- SM-1: the window length is checked from Retry-After (review thread 4953571090) ---------


def _assert_window_mismatch(result, check, expected_range: str, got: int) -> None:
    assert not result.passed and result.attempts == 1, result.notes
    assert result.failures[0].startswith("window mismatch: the 429 came at second ")
    assert f"Retry-After should be {expected_range} (+/- 3 s for clock skew), got {got}" in result.failures[0]
    assert f"production does not use a {check['window_seconds']} s window" in result.failures[0]
    _assert_names_config(result.failures[1], check)
    assert "RATE_LIMIT_WINDOW_SECONDS" in result.failures[1]


@pytest.mark.parametrize("production_window", [30, 20, 15, 10])
def test_shorter_production_window_fails_as_window_mismatch(production_window):
    # Config says 60 s, production RATE_LIMIT_WINDOW_SECONDS is shorter. The burst
    # (second 2.0 to 6.2) sits inside one short window too, so 20x200 + 429 come
    # back; only Retry-After (ceil(short_end - now)) shows the other window.
    clock = FakeClock()
    server = FixedWindowServer(clock, window=production_window)
    result = _run(AI_CHECK, server, clock)
    observed = math.ceil(production_window - 6.2)
    _assert_window_mismatch(result, AI_CHECK, "54..54", observed)
    assert len(server.calls) == 21  # no retry: a mismatch is not a window roll


def test_bot_example_retry_after_28_after_a_quick_post_burst_fails():
    # The review comment's case: a 30 s window, 429 with Retry-After 28. With
    # 0.3 s per request the 429 comes at second 8.3, so 60 s gives 52.
    clock = FakeClock()
    send = _scripted(clock, ["28"])
    result = _run(AI_CHECK, send, clock)
    _assert_window_mismatch(result, AI_CHECK, "52..52", 28)


def test_shorter_post_window_fails_as_window_mismatch():
    clock = FakeClock()
    server = FixedWindowServer(clock, limit=30, window=30, ok_status=422)
    result = _run(QA_CHECK, server, clock)
    # 31 requests x 0.2 s from second 2.0: the 429 at second 8.2.
    _assert_window_mismatch(result, QA_CHECK, "52..52", math.ceil(30 - 8.2))


def test_matching_window_passes_and_reports_the_expected_retry_after():
    clock = FakeClock()
    result = _run(AI_CHECK, FixedWindowServer(clock), clock)
    assert result.passed and result.failures == []
    assert "Retry-After '54' (a 60 s window gives 54..54)" in result.notes[0]


@pytest.mark.parametrize("skew", [0.5, 1.0, 2.0, 2.9, -0.5])
def test_clock_skew_within_the_tolerance_passes(skew):
    # Positive skew = API clock ahead of the runner: Retry-After is smaller.
    clock = FakeClock()
    result = _run(AI_CHECK, FixedWindowServer(clock, skew=skew), clock)
    assert result.passed and result.attempts == 1, result.failures


def test_clock_skew_beyond_the_tolerance_fails():
    # API clock 4.5 s ahead: Retry-After 50 < 54 - 3. More skew than the live
    # runs ever showed (0-1 s); flagged rather than guessed.
    clock = FakeClock()
    result = _run(AI_CHECK, FixedWindowServer(clock, skew=4.5), clock)
    _assert_window_mismatch(result, AI_CHECK, "54..54", 50)


@pytest.mark.parametrize(("value", "passed"), [("51", True), ("50", False), ("54", True), ("55", True)])
def test_retry_after_tolerance_boundaries(value, passed):
    # 429 sent at second 6.0, answered at 6.2: a 60 s window gives 54; the
    # band is 54 - 3 = 51 up to 54 + 3, the top capped earlier by the roll check.
    clock = FakeClock()
    result = _run(AI_CHECK, FixedWindowServer(clock, retry_after=lambda _n: value), clock)
    assert result.passed is passed, result.failures
    if not passed:
        assert result.failures[0].startswith("window mismatch")


def test_slow_last_request_widens_the_expected_range_to_its_send_time():
    # Request 21 takes 4 s (sent at second 6.0, answered at 10.0): the limiter
    # decided somewhere in between, so 50..54 are all consistent with 60 s.
    clock = FakeClock()
    server = FixedWindowServer(clock, latency=lambda n: 4.0 if n == 21 else 0.2, retry_after=lambda _n: "54")
    result = _run(AI_CHECK, server, clock)
    assert result.passed, result.failures
    assert "(a 60 s window gives 50..54)" in result.notes[0]


def test_window_mismatch_is_judged_after_the_window_roll_check():
    # Retry-After 58 after a 6.3 s burst is a roll (INCONCLUSIVE, retried), not a
    # window mismatch, even though 58 is outside 52 +/- 3.
    clock = FakeClock()
    send = _scripted(clock, ["58", "58"])
    result = _run(AI_CHECK, send, clock)
    assert not result.passed and result.failures[0] == "INCONCLUSIVE in 2 windows"
    assert not any("window mismatch" in f for f in result.failures)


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
        ({"settings": None}, "settings must map limit and window_seconds"),
        ({"settings": {"limit": "RATE_LIMIT_AI_PER_MINUTE"}}, "settings must map limit and window_seconds"),
        (
            {"settings": {"limit": "AI_PER_MINUTE", "window_seconds": "RATE_LIMIT_WINDOW_SECONDS"}},
            "settings must map limit and window_seconds",
        ),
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


def test_missing_settings_key_is_rejected(tmp_path):
    check = {k: v for k, v in AI_CHECK.items() if k != "settings"}
    with pytest.raises(SmokeConfigError, match="settings must map limit and window_seconds"):
        load_profile(_config(tmp_path, [check]), "production")


@pytest.mark.parametrize("value", [None, "d57f04d", LIMITER_SHA.upper(), 123])
def test_rate_limit_checks_need_the_full_limiter_sha(tmp_path, value):
    config = json.loads(DEFAULT_CONFIG.read_text(encoding="utf-8"))
    if value is None:
        config["profiles"]["production"].pop("rate_limit_min_revision")
    else:
        config["profiles"]["production"]["rate_limit_min_revision"] = value
    path = tmp_path / "smoke.json"
    path.write_text(json.dumps(config), encoding="utf-8")
    with pytest.raises(SmokeConfigError, match="rate_limit_min_revision must be the full 40-character SHA"):
        load_profile(path, "production")


def test_repository_config_settings_are_the_api_settings_with_these_defaults():
    """Each entry names real RateLimitSettings env vars, and its values are their defaults."""
    from app.core.rate_limit import RateLimitSettings

    prefix = RateLimitSettings.model_config["env_prefix"]
    fields = RateLimitSettings.model_fields
    profile = load_profile(DEFAULT_CONFIG, "production")
    for check in profile["rate_limit_checks"]:
        for key, env_name in check["settings"].items():
            assert env_name.startswith(prefix), env_name
            field_name = env_name[len(prefix) :].lower()
            assert field_name in fields, env_name
            assert check[key] == fields[field_name].default, (check["name"], key)
    assert profile["rate_limit_min_revision"] == LIMITER_SHA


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


def _patch_rate_limit_run(
    monkeypatch,
    clock: FakeClock,
    served: Optional[str] = None,
    includes: Optional[Callable[[str, str], Optional[bool]]] = None,
    **router_kwargs,
) -> _Router:
    from test_deploy_smoke import _site_serving

    site = _site_serving(served) if served else _healthy_get_site()
    router = _Router(clock, site, **router_kwargs)
    if includes is not None:
        monkeypatch.setattr(deploy_smoke, "git_includes", includes)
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
    # The revision gate needs the full history (git merge-base --is-ancestor).
    checkout = re.search(r"uses: actions/checkout@\S+.*?\n(\s+with:\n(?:\s{10}.*\n)+)", text)
    assert checkout and "fetch-depth: 0" in checkout.group(1)
    refs = re.findall(r"uses:\s*([^\s#]+)", text)
    assert refs
    for ref in refs:
        if ref.startswith("./"):
            continue  # reusable workflow in this repository
        assert re.fullmatch(r"[\w.-]+/[\w./-]+@[0-9a-f]{40}", ref), ref


# --- review thread 2: run only against a build that contains the limiter ---------------------

NEW_BUILD = "1111111111111111111111111111111111111111"
OLD_BUILD = "2222222222222222222222222222222222222222"


def _fake_history(ancestor: str, descendant: str) -> Optional[bool]:
    assert ancestor == LIMITER_SHA
    return {NEW_BUILD: True, OLD_BUILD: False}.get(descendant)


def test_gate_runs_on_a_build_that_contains_the_limiter():
    run, note = rate_limit_gate(NEW_BUILD, LIMITER_SHA, _fake_history)
    assert run and note == "served revision 111111111111 contains the limiter (d57f04d)"


def test_gate_skips_a_build_without_the_limiter_with_a_clear_reason():
    run, note = rate_limit_gate(OLD_BUILD, LIMITER_SHA, _fake_history)
    assert not run
    assert note.startswith("SKIPPED: production serves 222222222222, which does not contain the rate limiter (d57f04d")
    assert "rate_limit_min_revision in .qa/deploy-smoke.json" in note


@pytest.mark.parametrize("served", ["unknown", "", "not-a-sha"])
def test_gate_fails_closed_when_the_served_revision_is_unknown(served):
    def never(*_a):
        raise AssertionError("git asked about an unknown revision")

    run, note = rate_limit_gate(served, LIMITER_SHA, never)
    assert run and "checks run (fail closed)" in note


def test_gate_fails_closed_when_git_cannot_tell():
    run, note = rate_limit_gate("3333333", LIMITER_SHA, lambda *_a: None)
    assert run and note.startswith("git could not tell whether served revision 3333333 contains the limiter")


def test_gate_is_open_without_a_min_revision():
    assert rate_limit_gate(OLD_BUILD, "", _fake_history) == (True, "")


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
        env={
            "GIT_AUTHOR_NAME": "t",
            "GIT_AUTHOR_EMAIL": "t@example.invalid",
            "GIT_COMMITTER_NAME": "t",
            "GIT_COMMITTER_EMAIL": "t@example.invalid",
            "HOME": str(repo),
            "PATH": "/usr/bin:/bin",
        },
    ).stdout.strip()


@pytest.fixture
def history(tmp_path):
    """A real repository: before -> limiter -> after on main, and a side branch from before."""
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    shas = {}
    for name in ("before", "limiter", "after"):
        _git(repo, "commit", "-q", "--allow-empty", "-m", name)
        shas[name] = _git(repo, "rev-parse", "HEAD")
    _git(repo, "checkout", "-q", "-b", "side", shas["before"])
    _git(repo, "commit", "-q", "--allow-empty", "-m", "side")
    shas["side"] = _git(repo, "rev-parse", "HEAD")
    return repo, shas


def test_git_includes_reads_the_real_history(history):
    repo, shas = history
    assert git_includes(shas["limiter"], shas["after"], repo) is True
    assert git_includes(shas["limiter"], shas["limiter"], repo) is True
    assert git_includes(shas["limiter"], shas["after"][:7], repo) is True  # short served SHA
    assert git_includes(shas["limiter"], shas["before"], repo) is False
    assert git_includes(shas["limiter"], shas["side"], repo) is False


def test_git_includes_cannot_tell_an_unknown_commit_or_bad_input(history):
    repo, shas = history
    assert git_includes(shas["limiter"], "0" * 40, repo) is None
    assert git_includes(shas["limiter"], "HEAD", repo) is None  # only SHA-shaped values reach git
    assert git_includes(shas["limiter"], "--all", repo) is None


def test_git_includes_cannot_tell_in_a_shallow_clone(history, tmp_path):
    repo, shas = history
    shallow = tmp_path / "shallow"
    _git(tmp_path, "clone", "-q", "--depth", "1", "--branch", "main", f"file://{repo}", str(shallow))
    # Only "after" is present; a shallow clone must never answer "not an ancestor".
    assert git_includes(shas["limiter"], shas["after"], shallow) is None


def test_git_includes_without_git_cannot_tell(monkeypatch, history):
    repo, shas = history

    def no_git(*_a, **_k):
        raise FileNotFoundError("git")

    monkeypatch.setattr(deploy_smoke.subprocess, "run", no_git)
    assert git_includes(shas["limiter"], shas["after"], repo) is None


def test_old_build_skips_the_bursts_with_a_non_blocking_warning_and_a_notice(tmp_path, clean_env, capsys):
    clock = FakeClock()
    router = _patch_rate_limit_run(clean_env, clock, served=OLD_BUILD, includes=_fake_history)
    clean_env.setenv("GITHUB_ACTIONS", "true")
    code, report, markdown = _cli(tmp_path, clean_env, "--rate-limit-checks")

    assert router.ai.calls == [] and router.qa.calls == []
    assert code == 0 and report["verdict"] == "PASS"
    gate = report["checks"][-1]
    assert gate["name"] == "rate-limit-checks" and gate["passed"] is False and gate["blocking"] is False
    assert gate["url_path"] == "ai-rate-limit-same-ip,qa-post-rate-limit-same-ip"
    assert report["summary"]["warnings"] == 1
    assert "warning (non-blocking): SKIPPED: production serves 222222222222" in markdown
    assert "::notice title=Rate-limit checks skipped::SKIPPED: production serves" in capsys.readouterr().out


def test_new_build_runs_the_bursts_and_records_the_gate(tmp_path, clean_env):
    clock = FakeClock()
    router = _patch_rate_limit_run(clean_env, clock, served=NEW_BUILD, includes=_fake_history)
    code, report, _md = _cli(tmp_path, clean_env, "--rate-limit-checks")

    assert code == 0 and len(router.ai.calls) == 21 and len(router.qa.calls) == 31
    for check in report["checks"][-2:]:
        assert check["notes"][0] == "served revision 111111111111 contains the limiter (d57f04d)"


def test_new_build_without_the_limit_still_fails(tmp_path, clean_env):
    # The gate never turns a missing limiter on a W21+ build into a pass.
    clock = FakeClock()
    _patch_rate_limit_run(clean_env, clock, served=NEW_BUILD, includes=_fake_history, ai_enforce=False)
    code, report, _md = _cli(tmp_path, clean_env, "--rate-limit-checks")
    assert code == 1 and report["verdict"] == "FAIL"
    assert [c["name"] for c in report["checks"] if not c["passed"]] == ["ai-rate-limit-same-ip"]


def test_unknown_served_revision_runs_the_bursts_fail_closed(tmp_path, clean_env):
    clock = FakeClock()

    def never(*_a):
        raise AssertionError("git asked about an unknown revision")

    router = _patch_rate_limit_run(clean_env, clock, includes=never)  # /health has no revision
    code, report, _md = _cli(tmp_path, clean_env, "--rate-limit-checks")
    assert code == 0 and len(router.ai.calls) == 21
    assert "checks run (fail closed)" in report["checks"][-1]["notes"][0]
