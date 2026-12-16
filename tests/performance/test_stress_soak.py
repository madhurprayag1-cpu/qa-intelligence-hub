"""Unit tests for tests/performance/stress_soak.py (gap review S8).

Pure logic only: thresholds, knee detection, soak drift, cold-start probe,
target guard and reports. No network: HTTP clients are fakes.
"""

import json
from pathlib import Path

import pytest

import perf_gate
import stress_soak as ss

REPO_ROOT = Path(__file__).resolve().parents[2]
CONFIG = REPO_ROOT / ".qa" / "perf-thresholds.json"
HOSTS = ss.load_allowed_host_patterns(REPO_ROOT / ".qa" / "deploy-smoke.json")
PROD = "qa-intelligence-hub-flax.vercel.app"


def _summary(requests=100, failures=0, p95=100.0):
    return ss.Summary(
        requests, failures, round(failures / requests, 4) if requests else 0.0, p95 / 2, p95, p95 * 1.2, 10.0
    )


def _stress_profile(**thresholds):
    profile = json.loads(json.dumps(ss.load_profile(CONFIG, "stress")))
    profile["ramp"].update({"start_users": 5, "step_users": 5, "max_users": 30})
    profile["thresholds"].update(
        {"max_p95_ms": 1000, "max_failure_ratio": 0.05, "min_requests_per_step": 20, "min_knee_users": 10, **thresholds}
    )
    return profile


class FakeResponse:
    def __init__(self, status_code):
        self.status_code = status_code


class FakeClient:
    def __init__(self, statuses=None, error_paths=()):
        self.paths = []
        self.statuses = statuses or {}
        self.error_paths = error_paths
        self.closed = False

    def get(self, path):
        self.paths.append(path)
        route = path.split("?", 1)[0]
        if route in self.error_paths:
            raise TimeoutError("simulated timeout")
        return FakeResponse(self.statuses.get(route, 200))

    def close(self):
        self.closed = True


# ---------------------------------------------------------------- config
def test_shipped_profiles_are_valid_and_smoke_profile_unchanged_for_perf_gate():
    for name, kind in (("stress", "stress"), ("soak", "soak"), ("cold-start", "cold-start")):
        assert ss.load_profile(CONFIG, name)["kind"] == kind
    # The new profiles are additive: the nightly gate still loads its profile.
    assert perf_gate.load_profile(CONFIG, "nightly-smoke")["load"]["users"] == 10


def test_shipped_profiles_only_use_read_only_get_paths():
    config = json.loads(CONFIG.read_text(encoding="utf-8"))
    for name in ("stress", "soak"):
        for spec in config["profiles"][name]["requests"]:
            assert spec["path"].split("?")[0] in ss.READ_ONLY_PATHS
    for path in config["profiles"]["cold-start"]["probe"]["paths"]:
        assert path in ss.READ_ONLY_PATHS


@pytest.mark.parametrize(
    "path",
    [
        "/bookings",
        "/payments",
        "/qa/performance/stress-test",
        "//evil.example/health",
        "/health/../bookings",
        "https://x/health",
    ],
)
def test_profile_with_non_read_only_path_is_rejected(path):
    profile = _stress_profile()
    profile["requests"] = [{"name": "x", "path": path, "weight": 1}]
    with pytest.raises(ss.LoadConfigError):
        ss.validate_profile("p", profile)


def test_profile_rejects_unknown_kind_and_keys():
    with pytest.raises(ss.LoadConfigError, match="kind"):
        ss.validate_profile("p", {"kind": "spike"})
    profile = _stress_profile()
    profile["ramp"]["users"] = 3
    with pytest.raises(ss.LoadConfigError, match="unknown keys"):
        ss.validate_profile("p", profile)
    with pytest.raises(ss.LoadConfigError, match="not found"):
        ss.load_profile(CONFIG, "does-not-exist")


def test_duration_override_and_plan():
    stress = ss.apply_duration(ss.load_profile(CONFIG, "stress"), 2)
    assert stress["ramp"]["step_duration_s"] == 2
    assert ss.planned_duration_s(stress) == 2 * len(ss.ramp_levels(stress["ramp"]))
    soak = ss.apply_duration(ss.load_profile(CONFIG, "soak"), 600)
    assert ss.planned_duration_s(soak) == 600
    cold = ss.apply_duration(ss.load_profile(CONFIG, "cold-start"), 5)
    assert cold["probe"]["idle_s"] == 5
    with pytest.raises(ss.LoadConfigError, match="shorter than one soak window"):
        ss.apply_duration(ss.load_profile(CONFIG, "soak"), 10)
    assert ss.ramp_levels({"start_users": 5, "step_users": 5, "max_users": 22}) == [5, 10, 15, 20]


# ---------------------------------------------------------------- target guard
def test_production_host_is_refused_without_explicit_confirmation():
    with pytest.raises(ss.TargetRefused, match="production host"):
        ss.validate_target(f"https://{PROD}", HOSTS, [PROD])
    assert ss.validate_target(f"https://{PROD}/", HOSTS, [PROD], allow_production=True) == f"https://{PROD}"


def test_extra_production_host_is_guarded_too():
    preview = "qa-intelligence-hub-git-main-qa-intelligence-hub.vercel.app"
    assert ss.validate_target(f"https://{preview}", HOSTS, [PROD]) == f"https://{preview}"
    with pytest.raises(ss.TargetRefused, match="production host"):
        ss.validate_target(f"https://{preview}", HOSTS, [PROD, preview])


@pytest.mark.parametrize(
    "url",
    [
        "https://example.com",  # not this project's host
        "https://evil-qa-intelligence-hub-flax.vercel.app",
        f"http://{PROD}",  # remote must be https
        "https://qa-intelligence-hub-git-x-qa-intelligence-hub.vercel.app:8443",
        "https://user:pw@qa-intelligence-hub-git-x-qa-intelligence-hub.vercel.app",
        "https://qa-intelligence-hub-git-x-qa-intelligence-hub.vercel.app/api",
        "http://127.0.0.1:8000/health?x=1",
        "ftp://127.0.0.1",
        "",
    ],
)
def test_unsafe_targets_are_refused(url):
    with pytest.raises(ss.TargetRefused):
        ss.validate_target(url, HOSTS, [PROD], allow_production=True)


def test_loopback_targets_may_use_http():
    assert ss.validate_target("http://127.0.0.1:8000", HOSTS, [PROD]) == "http://127.0.0.1:8000"
    assert ss.validate_target("http://localhost:8000/", HOSTS, [PROD]) == "http://localhost:8000"


def test_cli_dry_run_refuses_production_and_sends_nothing(capsys):
    assert ss.main(["run", "--profile", "stress", "--base-url", f"https://{PROD}", "--dry-run"]) == 2
    assert "production host" in capsys.readouterr().err
    assert (
        ss.main(["run", "--profile", "stress", "--base-url", "http://127.0.0.1:9", "--duration-s", "1", "--dry-run"])
        == 0
    )
    plan = json.loads(capsys.readouterr().out.strip())
    assert plan["kind"] == "stress" and plan["planned_duration_s"] == len(
        ss.ramp_levels(ss.load_profile(CONFIG, "stress")["ramp"])
    )


def test_cli_refuses_plan_longer_than_max_total():
    assert (
        ss.main(["run", "--profile", "soak", "--base-url", "http://127.0.0.1:9", "--max-total-s", "60", "--dry-run"])
        == 2
    )


# ---------------------------------------------------------------- statistics
def test_percentile_nearest_rank_and_summary():
    values = list(range(1, 101))
    assert ss.percentile(values, 50) == 50
    assert ss.percentile(values, 95) == 95
    assert ss.percentile([], 95) is None
    samples = [ss.Sample(0, "a", 10, 200), ss.Sample(0, "a", 20, 503), ss.Sample(0, "a", 30, 0)]
    summary = ss.summarize(samples, 2.0)
    assert (summary.requests, summary.failures, summary.rps) == (3, 2, 1.5)
    assert summary.statuses == {"0": 1, "200": 1, "503": 1}


# ---------------------------------------------------------------- stress
def test_stress_reports_knee_at_last_step_before_p95_breaks():
    profile = _stress_profile()
    p95_by_users = {5: 200.0, 10: 400.0, 15: 900.0, 20: 1400.0, 25: 3000.0}
    calls = []

    def run_step(users):
        calls.append(users)
        return _summary(p95=p95_by_users[users])

    report = ss.run_stress(profile, run_step)
    assert calls == [5, 10, 15, 20]  # stops at the first broken step
    assert report["knee_users"] == 15
    assert report["broke_at_users"] == 20
    assert "p95 1400.0 ms > 1000 ms" in report["break_reasons"][0]
    assert report["passed"] and not report["saturated"]
    assert "Knee: **15 users**" in ss.render_markdown({**report, "metadata": {}})


def test_stress_breaks_on_failure_ratio_and_too_few_requests():
    profile = _stress_profile()
    step = ss.judge_step(10, _summary(requests=100, failures=6), profile["thresholds"])
    assert step.broke and "failure ratio 0.06 > 0.05" in step.reasons[0]
    step = ss.judge_step(10, _summary(requests=5), profile["thresholds"])
    assert step.broke and "only 5 requests" in step.reasons[0]
    assert not ss.judge_step(10, _summary(requests=100, failures=5), profile["thresholds"]).broke


def test_stress_fails_when_knee_below_minimum():
    report = ss.run_stress(_stress_profile(min_knee_users=10), lambda users: _summary(p95=5000.0))
    assert report["knee_users"] == 0 and not report["passed"]
    report = ss.run_stress(_stress_profile(), lambda users: _summary(p95=200.0 if users < 10 else 5000.0))
    assert report["knee_users"] == 5 and not report["passed"]


def test_stress_reports_throughput_peak():
    rps = {5: 40.0, 10: 80.0, 15: 120.0, 20: 110.0, 25: 90.0, 30: 85.0}

    def run_step(users):
        summary = _summary(p95=100.0)
        summary.rps = rps[users]
        return summary

    report = ss.run_stress(_stress_profile(), run_step)
    assert (report["peak_rps"], report["peak_rps_users"]) == (120.0, 15)
    assert "Peak throughput: 120.0 RPS at 15 users." in ss.render_markdown({**report, "metadata": {}})


def test_stress_without_break_reports_saturated_ramp():
    report = ss.run_stress(_stress_profile(), lambda users: _summary(p95=100.0))
    assert report["saturated"] and report["knee_users"] == 30 and report["passed"]
    assert "no break up to 30 users" in ss.render_markdown({**report, "metadata": {}})


# ---------------------------------------------------------------- soak
def _soak_profile(**thresholds):
    profile = json.loads(json.dumps(ss.load_profile(CONFIG, "soak")))
    profile["steady"].update({"users": 2, "duration_s": 80, "window_s": 10, "warmup_windows": 1})
    profile["thresholds"].update(
        {
            "max_p95_ms": 1000,
            "max_failure_ratio": 0.01,
            "max_window_failure_ratio": 0.05,
            "max_p95_drift_ratio": 1.5,
            "min_requests": 50,
            "min_windows": 3,
            **thresholds,
        }
    )
    return profile


def _soak_samples(latency_for_window, status_for=lambda window, i: 200, per_window=20, windows=8):
    return [
        ss.Sample(w * 10 + i * 0.4, "/airports", latency_for_window(w), status_for(w, i))
        for w in range(windows)
        for i in range(per_window)
    ]


def test_soak_with_flat_latency_passes_and_excludes_warmup():
    # Warm-up window 0 is slow and must not count toward p95 or drift.
    samples = _soak_samples(lambda w: 900.0 if w == 0 else 100.0)
    report = ss.evaluate_soak(samples, 80, _soak_profile(max_p95_ms=500))
    assert report["passed"], report["checks"]
    assert report["p95_drift_ratio"] == 1.0
    assert report["overall"]["requests"] == 140


def test_soak_detects_p95_drift():
    samples = _soak_samples(lambda w: 100.0 + 60.0 * w)  # windows 1..7: 160 -> 520 ms
    report = ss.evaluate_soak(samples, 80, _soak_profile())
    drift = next(c for c in report["checks"] if c["metric"] == "max_p95_drift_ratio")
    assert not drift["passed"] and drift["actual"] > 1.5
    assert not report["passed"]


def test_soak_detects_late_error_burst_and_empty_window():
    burst = _soak_samples(lambda w: 100.0, status_for=lambda w, i: 503 if w == 7 and i < 5 else 200)
    report = ss.evaluate_soak(burst, 80, _soak_profile(max_failure_ratio=0.05))
    failed = {c["metric"] for c in report["checks"] if not c["passed"]}
    assert failed == {"max_window_failure_ratio"}  # 5/20 in one window; 5/140 overall is under 5%
    gap = [s for s in _soak_samples(lambda w: 100.0) if not 40 <= s.offset_s < 50]
    report = ss.evaluate_soak(gap, 80, _soak_profile())
    assert "empty_windows" in {c["metric"] for c in report["checks"] if not c["passed"]}


def test_soak_too_short_fails_min_windows():
    samples = _soak_samples(lambda w: 100.0, windows=3)
    report = ss.evaluate_soak(samples, 30, _soak_profile())
    assert "min_windows" in {c["metric"] for c in report["checks"] if not c["passed"]}


# ---------------------------------------------------------------- cold start
def test_cold_start_waits_idle_then_uses_a_fresh_client():
    profile = ss.load_profile(CONFIG, "cold-start")
    events, clients = [], []

    def factory():
        events.append("client")
        clients.append(FakeClient())
        return clients[-1]

    cold, warm = ss.run_cold_start(factory, profile, sleep=lambda s: events.append(("sleep", s)))
    assert events == [("sleep", profile["probe"]["idle_s"]), "client"]
    assert [c["path"] for c in cold] == profile["probe"]["paths"]
    assert len(warm) == profile["probe"]["warm_samples"] * len(profile["probe"]["paths"])
    assert clients[0].closed


def test_cold_start_thresholds():
    profile = ss.load_profile(CONFIG, "cold-start")
    warm = [{"path": "/health", "status": 200, "latency_ms": 50.0}] * 3
    ok = ss.evaluate_cold_start([{"path": "/health", "status": 200, "latency_ms": 2500.0}], warm, profile)
    assert ok["passed"] and ok["paths"][0]["cold_to_warm_ratio"] == 50.0
    slow = ss.evaluate_cold_start([{"path": "/health", "status": 200, "latency_ms": 12000.0}], warm, profile)
    assert {c["metric"] for c in slow["checks"] if not c["passed"]} == {"max_first_request_ms"}
    failed = ss.evaluate_cold_start([{"path": "/health", "status": 0, "latency_ms": 30000.0}], [], profile)
    assert "failed_requests" in {c["metric"] for c in failed["checks"] if not c["passed"]}
    assert not ss.evaluate_cold_start([], [], profile)["passed"]


# ---------------------------------------------------------------- execution
def test_run_load_sends_only_get_to_allowlisted_paths_and_counts_errors():
    clients = []

    def factory():
        clients.append(FakeClient(statuses={"/airports": 503}, error_paths={"/health"}))
        return clients[-1]

    specs = [
        {"name": "/airports", "path": "/airports", "weight": 1},
        {"name": "/health", "path": "/health", "weight": 1},
        {
            "name": "/search/flights",
            "path": "/search/flights?origin=LHR&destination=JFK&travel_date={travel_date}",
            "weight": 1,
        },
    ]
    samples, elapsed = ss.run_load(factory, specs, users=3, duration_s=0.2, think_time_s=0.01, seed=1)
    assert len(clients) == 3 and all(c.closed for c in clients)
    assert elapsed >= 0.2 and samples
    sent = [p for c in clients for p in c.paths]
    assert all(p.split("?")[0] in ss.READ_ONLY_PATHS and "{" not in p for p in sent)
    statuses = {s.name: s.status for s in samples}
    assert statuses.get("/airports", 503) == 503 and statuses.get("/health", 0) == 0


def test_timed_get_refuses_paths_outside_allowlist():
    with pytest.raises(ss.LoadConfigError):
        ss.timed_get(FakeClient(), "/bookings")


def test_execute_stress_end_to_end_with_fake_client(tmp_path):
    profile = ss.apply_duration(_stress_profile(min_requests_per_step=1, min_knee_users=5), 0.05)
    report = ss.execute("stress", profile, "http://127.0.0.1:9", client_factory=FakeClient)
    assert report["saturated"] and report["passed"]
    assert report["metadata"]["profile"] == "stress"
    assert "## Load stress (stress): PASSED" in ss.render_markdown(report)
