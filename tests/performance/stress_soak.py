"""Stress, soak and cold-start load profiles (gap review S8).

The nightly Locust smoke (``tests/performance/locustfile.py`` checked by
``qa-engine/perf_gate.py``) runs 10 users for 60 s on a CI runner. This module
adds the three runs it does not cover, with thresholds kept as their own
profiles in ``.qa/perf-thresholds.json``:

``stress``
    Ramp concurrent users step by step until a step's p95 or failure ratio
    breaks the profile's limit. Reports the knee: the highest user count that
    still met the limits. Fails when the knee is below ``min_knee_users``.
``soak``
    Hold a steady user count for a configurable duration, split the run into
    windows and check the overall p95 and failure ratio, every window's
    failure ratio, and p95 drift (late windows against early windows).
``cold-start``
    Wait idle, then measure the first request(s) against the base URL, then
    the same paths warm. Fails when the first request is slower than
    ``max_first_request_ms`` or any probe request fails.

Safety:
- Only GET requests to an allowlist of read-only paths (``READ_ONLY_PATHS``);
  the request function has no other method, so a profile cannot add writes.
- Loopback hosts (local SUT) may use http. Any other host must be https and
  fully match ``allowed_host_patterns`` in ``.qa/deploy-smoke.json`` (this
  project's own Vercel hosts), so the tool cannot be pointed at a third party.
- The production host is refused unless ``--allow-production`` is passed; the
  workflow passes it only when the operator typed the production hostname.
- Redirects are not followed and no credentials are sent.
- ``--dry-run`` validates the profile and target and prints the plan without
  sending a request.

Usage (see ``.github/workflows/load-stress-soak.yml`` and docs/PERFORMANCE.md)::

    python tests/performance/stress_soak.py run --profile stress \\
        --base-url http://127.0.0.1:8000 --duration-s 10 \\
        --output-json stress.json --output-markdown stress.md

Exit codes: 0 thresholds met, 1 a threshold breached, 2 bad input or a
refused target (nothing was sent).
"""

from __future__ import annotations

import argparse
import json
import math
import os
import random
import re
import sys
import threading
import time
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence
from urllib.parse import urlsplit

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CONFIG = REPO_ROOT / ".qa" / "perf-thresholds.json"
DEFAULT_HOSTS_CONFIG = REPO_ROOT / ".qa" / "deploy-smoke.json"
DEFAULT_PRODUCTION_HOST = "qa-intelligence-hub-flax.vercel.app"
SUPPORTED_SCHEMA = 1
USER_AGENT = "qa-intelligence-hub-load-stress-soak/1"
LOOPBACK_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})
# Read-only GET routes that need no auth. Anything else is refused.
READ_ONLY_PATHS = frozenset(
    {
        "/health",
        "/health/ready",
        "/airports",
        "/airlines",
        "/search/flights",
        "/bookings/ancillaries/catalog",
    }
)
KINDS = ("stress", "soak", "cold-start")
SECTION_KEYS = {
    "stress": {
        "ramp": {"start_users", "step_users", "max_users", "step_duration_s", "think_time_s"},
        "thresholds": {"max_p95_ms", "max_failure_ratio", "min_requests_per_step", "min_knee_users"},
    },
    "soak": {
        "steady": {"users", "duration_s", "window_s", "warmup_windows", "think_time_s"},
        "thresholds": {
            "max_p95_ms",
            "max_failure_ratio",
            "max_window_failure_ratio",
            "max_p95_drift_ratio",
            "min_requests",
            "min_windows",
        },
    },
    "cold-start": {
        "probe": {"idle_s", "paths", "warm_samples"},
        "thresholds": {"max_first_request_ms", "max_cold_request_ms"},
    },
}
TOP_LEVEL_KEYS = {"kind", "description", "requests", "request_timeout_s"} | {
    section for sections in SECTION_KEYS.values() for section in sections
}
TRAVEL_DATE_TOKEN = "{travel_date}"
TRAVEL_DATE_HORIZON_DAYS = 30


class LoadConfigError(ValueError):
    """A profile or argument that cannot be run (exit code 2)."""


class TargetRefused(LoadConfigError):
    """A base URL the tool will not send load to (exit code 2)."""


# --------------------------------------------------------------------------
# Configuration and target validation
# --------------------------------------------------------------------------
def _check_read_only_path(path: Any) -> str:
    if not isinstance(path, str) or not path.startswith("/") or path.startswith("//"):
        raise LoadConfigError(f"path {path!r} must start with a single /")
    if ".." in path or "#" in path or "://" in path:
        raise LoadConfigError(f"path {path!r} must not contain '..', '#' or a scheme")
    route = path.split("?", 1)[0]
    if route not in READ_ONLY_PATHS:
        raise LoadConfigError(f"path {route!r} is not an allowed read-only GET route {sorted(READ_ONLY_PATHS)}")
    return path


def _number(section: str, key: str, value: Any) -> float:
    if not isinstance(value, (int, float)) or isinstance(value, bool) or value < 0:
        raise LoadConfigError(f"{section}.{key} must be a non-negative number")
    return value


def validate_profile(name: str, profile: Dict[str, Any]) -> Dict[str, Any]:
    kind = profile.get("kind")
    if kind not in KINDS:
        raise LoadConfigError(f"profile {name!r} has kind {kind!r}; this tool runs {list(KINDS)}")
    unknown = set(profile) - TOP_LEVEL_KEYS
    if unknown:
        raise LoadConfigError(f"profile {name!r} has unknown keys {sorted(unknown)}")
    for section, allowed in SECTION_KEYS[kind].items():
        values = profile.get(section)
        if not isinstance(values, dict) or not values:
            raise LoadConfigError(f"profile {name!r} needs a non-empty {section!r} section")
        extra = set(values) - allowed
        if extra:
            raise LoadConfigError(f"profile {name!r} {section} has unknown keys {sorted(extra)}")
        missing = allowed - set(values) - {"think_time_s", "warmup_windows"}
        if missing:
            raise LoadConfigError(f"profile {name!r} {section} is missing {sorted(missing)}")
        for key, value in values.items():
            if key == "paths":
                if not isinstance(value, list) or not value:
                    raise LoadConfigError(f"profile {name!r} probe.paths must be a non-empty list")
                for path in value:
                    _check_read_only_path(path)
            else:
                _number(section, key, value)
    if kind in ("stress", "soak"):
        requests = profile.get("requests")
        if not isinstance(requests, list) or not requests:
            raise LoadConfigError(f"profile {name!r} needs a non-empty 'requests' list")
        for spec in requests:
            if not isinstance(spec, dict) or set(spec) - {"name", "path", "weight"} or not spec.get("name"):
                raise LoadConfigError(f"request {spec!r} needs only name, path and weight")
            _check_read_only_path(spec.get("path"))
            weight = spec.get("weight", 1)
            if not isinstance(weight, int) or isinstance(weight, bool) or weight < 1:
                raise LoadConfigError(f"request {spec['name']!r} weight must be a positive integer")
    if kind == "stress":
        ramp = profile["ramp"]
        if ramp["start_users"] < 1 or ramp["step_users"] < 1 or ramp["max_users"] < ramp["start_users"]:
            raise LoadConfigError(f"profile {name!r} ramp needs 1 <= start_users <= max_users and step_users >= 1")
        if ramp["step_duration_s"] <= 0:
            raise LoadConfigError(f"profile {name!r} ramp.step_duration_s must be > 0")
    if kind == "soak":
        steady = profile["steady"]
        if steady["users"] < 1 or steady["window_s"] <= 0 or steady["duration_s"] < steady["window_s"]:
            raise LoadConfigError(f"profile {name!r} steady needs users >= 1 and duration_s >= window_s > 0")
    return profile


def load_profile(config_path: Path, name: str) -> Dict[str, Any]:
    try:
        config = json.loads(Path(config_path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as err:
        raise LoadConfigError(f"cannot read threshold config {config_path}: {err}") from err
    if config.get("schema_version") != SUPPORTED_SCHEMA:
        raise LoadConfigError(f"unsupported schema_version in {config_path}")
    profiles = config.get("profiles") or {}
    if name not in profiles:
        raise LoadConfigError(f"profile {name!r} not found; available: {sorted(profiles)}")
    return validate_profile(name, dict(profiles[name]))


def apply_duration(profile: Dict[str, Any], duration_s: Optional[float]) -> Dict[str, Any]:
    """Override the profile's main duration: stress step, soak total, cold-start idle."""
    if duration_s is None:
        return profile
    if duration_s <= 0:
        raise LoadConfigError("--duration-s must be > 0")
    updated = json.loads(json.dumps(profile))
    kind = updated["kind"]
    if kind == "stress":
        updated["ramp"]["step_duration_s"] = duration_s
    elif kind == "soak":
        if duration_s < updated["steady"]["window_s"]:
            raise LoadConfigError(
                f"--duration-s {duration_s} is shorter than one soak window ({updated['steady']['window_s']} s)"
            )
        updated["steady"]["duration_s"] = duration_s
    else:
        updated["probe"]["idle_s"] = duration_s
    return updated


def ramp_levels(ramp: Dict[str, Any]) -> List[int]:
    start, step, top = int(ramp["start_users"]), int(ramp["step_users"]), int(ramp["max_users"])
    return list(range(start, top + 1, step))


def planned_duration_s(profile: Dict[str, Any]) -> float:
    kind = profile["kind"]
    if kind == "stress":
        return len(ramp_levels(profile["ramp"])) * float(profile["ramp"]["step_duration_s"])
    if kind == "soak":
        return float(profile["steady"]["duration_s"])
    probe = profile["probe"]
    timeout = float(profile.get("request_timeout_s", 30))
    return float(probe["idle_s"]) + (1 + int(probe["warm_samples"])) * len(probe["paths"]) * timeout


def load_allowed_host_patterns(hosts_config: Path) -> List[str]:
    try:
        config = json.loads(Path(hosts_config).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as err:
        raise LoadConfigError(f"cannot read host allowlist {hosts_config}: {err}") from err
    patterns = config.get("allowed_host_patterns") or []
    if not patterns:
        raise LoadConfigError(f"{hosts_config} has no allowed_host_patterns")
    for pattern in patterns:
        try:
            re.compile(pattern)
        except re.error as err:
            raise LoadConfigError(f"invalid allowed_host_patterns entry {pattern!r}: {err}") from err
    return patterns


def validate_target(
    base_url: str,
    allowed_patterns: Sequence[str],
    production_hosts: Sequence[str],
    allow_production: bool = False,
) -> str:
    """Return the normalised base URL, or raise TargetRefused."""
    try:
        parts = urlsplit((base_url or "").strip())
        port = parts.port
    except ValueError as err:
        raise TargetRefused(f"base URL is not valid: {err}") from err
    host = (parts.hostname or "").lower()
    if not host:
        raise TargetRefused("base URL has no host")
    if parts.username or parts.password or parts.query or parts.fragment or parts.path not in ("", "/"):
        raise TargetRefused("base URL must be scheme://host[:port] with no credentials, path, query or fragment")
    if host in LOOPBACK_HOSTS:
        if parts.scheme not in ("http", "https"):
            raise TargetRefused(f"base URL must use http or https, got {parts.scheme or 'none'!r}")
        return f"{parts.scheme}://{parts.netloc}"
    if host in {h.lower() for h in production_hosts if h} and not allow_production:
        raise TargetRefused(
            f"{host} is the production host. Refusing to load it without --allow-production "
            "(workflow input confirm_production must equal the hostname)."
        )
    if parts.scheme != "https":
        raise TargetRefused(f"remote base URL must use https, got {parts.scheme or 'none'!r}")
    if port is not None:
        raise TargetRefused("remote base URL must not set a port")
    if not any(re.fullmatch(pattern, host) for pattern in allowed_patterns):
        raise TargetRefused(f"host {host!r} does not match allowed_host_patterns in .qa/deploy-smoke.json")
    return f"https://{host}"


# --------------------------------------------------------------------------
# Statistics
# --------------------------------------------------------------------------
@dataclass
class Sample:
    offset_s: float
    name: str
    latency_ms: float
    status: int  # 0 = transport error or timeout

    @property
    def ok(self) -> bool:
        return 200 <= self.status < 300


@dataclass
class Summary:
    requests: int
    failures: int
    failure_ratio: float
    p50_ms: Optional[float]
    p95_ms: Optional[float]
    p99_ms: Optional[float]
    rps: float
    statuses: Dict[str, int] = field(default_factory=dict)


def percentile(values: Sequence[float], pct: float) -> Optional[float]:
    """Nearest-rank percentile; None when there are no values."""
    if not values:
        return None
    ordered = sorted(values)
    rank = max(1, math.ceil(pct / 100.0 * len(ordered)))
    return round(ordered[min(rank, len(ordered)) - 1], 2)


def summarize(samples: Sequence[Sample], duration_s: float) -> Summary:
    latencies = [s.latency_ms for s in samples]
    failures = sum(1 for s in samples if not s.ok)
    statuses: Dict[str, int] = {}
    for s in samples:
        statuses[str(s.status)] = statuses.get(str(s.status), 0) + 1
    count = len(samples)
    return Summary(
        requests=count,
        failures=failures,
        failure_ratio=round(failures / count, 4) if count else 0.0,
        p50_ms=percentile(latencies, 50),
        p95_ms=percentile(latencies, 95),
        p99_ms=percentile(latencies, 99),
        rps=round(count / duration_s, 3) if duration_s > 0 else 0.0,
        statuses=dict(sorted(statuses.items())),
    )


@dataclass
class Check:
    target: str
    metric: str
    threshold: Optional[float]
    actual: Optional[float]
    passed: bool
    detail: str = ""


# --------------------------------------------------------------------------
# Load execution (closed loop: each user sends its next GET when the last ends)
# --------------------------------------------------------------------------
def render_path(path: str, rng: random.Random, today: Optional[date] = None) -> str:
    if TRAVEL_DATE_TOKEN in path:
        day = (today or date.today()) + timedelta(days=rng.randint(1, TRAVEL_DATE_HORIZON_DAYS))
        path = path.replace(TRAVEL_DATE_TOKEN, day.isoformat())
    return path


def make_http_client_factory(base_url: str, timeout_s: float) -> Callable[[], Any]:
    def factory():
        import httpx  # imported lazily so --dry-run and unit tests need no HTTP stack

        return httpx.Client(
            base_url=base_url,
            timeout=timeout_s,
            follow_redirects=False,
            headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
        )

    return factory


def timed_get(client: Any, path: str) -> tuple[int, float]:
    """The only request this module sends: a GET to an allowlisted path."""
    _check_read_only_path(path.split("?", 1)[0])
    started = time.perf_counter()
    try:
        status = int(client.get(path).status_code)
    except Exception:  # transport errors and timeouts are failed samples
        status = 0
    return status, round((time.perf_counter() - started) * 1000.0, 2)


def run_load(
    client_factory: Callable[[], Any],
    specs: Sequence[Dict[str, Any]],
    users: int,
    duration_s: float,
    think_time_s: float = 0.0,
    seed: Optional[int] = None,
) -> tuple[List[Sample], float]:
    """Run ``users`` closed-loop workers for ``duration_s``; return samples and wall time."""
    samples: List[Sample] = []
    lock = threading.Lock()
    weights = [int(spec.get("weight", 1)) for spec in specs]
    started = time.monotonic()
    deadline = started + duration_s

    def worker(index: int) -> None:
        rng = random.Random(None if seed is None else seed + index)
        client = client_factory()
        try:
            while time.monotonic() < deadline:
                spec = rng.choices(specs, weights=weights)[0]
                sent_at = time.monotonic() - started
                status, latency_ms = timed_get(client, render_path(spec["path"], rng))
                with lock:
                    samples.append(Sample(round(sent_at, 3), spec["name"], latency_ms, status))
                if think_time_s:
                    time.sleep(think_time_s)
        finally:
            close = getattr(client, "close", None)
            if callable(close):
                close()

    threads = [threading.Thread(target=worker, args=(i,), daemon=True) for i in range(users)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    return sorted(samples, key=lambda s: s.offset_s), time.monotonic() - started


# --------------------------------------------------------------------------
# Stress: ramp until p95 or failure ratio breaks, report the knee
# --------------------------------------------------------------------------
@dataclass
class StepResult:
    users: int
    summary: Summary
    broke: bool
    reasons: List[str]


def judge_step(users: int, summary: Summary, thresholds: Dict[str, Any]) -> StepResult:
    reasons: List[str] = []
    min_requests = thresholds["min_requests_per_step"]
    if summary.requests < min_requests:
        reasons.append(f"only {summary.requests} requests (< {min_requests})")
    if summary.failure_ratio > thresholds["max_failure_ratio"]:
        reasons.append(f"failure ratio {summary.failure_ratio} > {thresholds['max_failure_ratio']}")
    if summary.p95_ms is None or summary.p95_ms > thresholds["max_p95_ms"]:
        reasons.append(f"p95 {summary.p95_ms} ms > {thresholds['max_p95_ms']} ms")
    return StepResult(users, summary, bool(reasons), reasons)


def evaluate_stress(steps: Sequence[StepResult], thresholds: Dict[str, Any], max_users: int) -> Dict[str, Any]:
    knee = 0
    broke_at: Optional[StepResult] = None
    for step in steps:
        if step.broke:
            broke_at = step
            break
        knee = step.users
    min_knee = thresholds["min_knee_users"]
    # Throughput knee: the step with the highest RPS. Past it, more users only queue.
    peak = max(steps, key=lambda s: s.summary.rps, default=None)
    checks = [
        Check(
            "ramp",
            "min_knee_users",
            min_knee,
            knee,
            knee >= min_knee,
            "" if knee >= min_knee else "limits broke before the required concurrency",
        )
    ]
    return {
        "kind": "stress",
        "passed": all(c.passed for c in checks),
        "knee_users": knee,
        "broke_at_users": broke_at.users if broke_at else None,
        "break_reasons": broke_at.reasons if broke_at else [],
        "saturated": broke_at is None,
        "max_users": max_users,
        "peak_rps": peak.summary.rps if peak else None,
        "peak_rps_users": peak.users if peak else None,
        "checks": [asdict(c) for c in checks],
        "steps": [{"users": s.users, "broke": s.broke, "reasons": s.reasons, **asdict(s.summary)} for s in steps],
    }


def run_stress(profile: Dict[str, Any], run_step: Callable[[int], Summary]) -> Dict[str, Any]:
    thresholds = profile["thresholds"]
    steps: List[StepResult] = []
    for users in ramp_levels(profile["ramp"]):
        step = judge_step(users, run_step(users), thresholds)
        steps.append(step)
        if step.broke:
            break
    return evaluate_stress(steps, thresholds, int(profile["ramp"]["max_users"]))


# --------------------------------------------------------------------------
# Soak: steady load, p95 drift and error rate
# --------------------------------------------------------------------------
def window_summaries(samples: Sequence[Sample], duration_s: float, window_s: float) -> List[Summary]:
    count = int(duration_s // window_s)
    buckets: List[List[Sample]] = [[] for _ in range(count)]
    for sample in samples:
        index = int(sample.offset_s // window_s)
        if 0 <= index < count:
            buckets[index].append(sample)
    return [summarize(bucket, window_s) for bucket in buckets]


def _mean(values: Sequence[float]) -> Optional[float]:
    return round(sum(values) / len(values), 2) if values else None


def evaluate_soak(samples: Sequence[Sample], duration_s: float, profile: Dict[str, Any]) -> Dict[str, Any]:
    steady, thresholds = profile["steady"], profile["thresholds"]
    window_s = float(steady["window_s"])
    warmup = int(steady.get("warmup_windows", 0))
    windows = window_summaries(samples, duration_s, window_s)
    usable = windows[warmup:]
    measured = [s for s in samples if s.offset_s >= warmup * window_s and s.offset_s < len(windows) * window_s]
    overall = summarize(measured, max(len(usable) * window_s, 0.001))
    k = max(1, len(usable) // 4)
    early = _mean([w.p95_ms for w in usable[:k] if w.p95_ms is not None])
    late = _mean([w.p95_ms for w in usable[-k:] if w.p95_ms is not None])
    drift = round(late / early, 3) if early and late is not None else None
    empty = sum(1 for w in usable if w.requests == 0)
    worst_window = max((w.failure_ratio for w in usable), default=None)

    checks = [
        Check(
            "soak",
            "min_windows",
            thresholds["min_windows"],
            len(usable),
            len(usable) >= thresholds["min_windows"],
            f"{warmup} warm-up window(s) excluded",
        ),
        Check(
            "soak",
            "empty_windows",
            0,
            empty,
            empty == 0,
            "" if empty == 0 else "a window with no requests is missing evidence",
        ),
        Check(
            "soak",
            "min_requests",
            thresholds["min_requests"],
            overall.requests,
            overall.requests >= thresholds["min_requests"],
        ),
        Check(
            "soak",
            "max_failure_ratio",
            thresholds["max_failure_ratio"],
            overall.failure_ratio,
            overall.requests > 0 and overall.failure_ratio <= thresholds["max_failure_ratio"],
        ),
        Check(
            "soak",
            "max_p95_ms",
            thresholds["max_p95_ms"],
            overall.p95_ms,
            overall.p95_ms is not None and overall.p95_ms <= thresholds["max_p95_ms"],
        ),
        Check(
            "soak",
            "max_window_failure_ratio",
            thresholds["max_window_failure_ratio"],
            worst_window,
            worst_window is not None and worst_window <= thresholds["max_window_failure_ratio"],
        ),
        Check(
            "soak",
            "max_p95_drift_ratio",
            thresholds["max_p95_drift_ratio"],
            drift,
            drift is not None and drift <= thresholds["max_p95_drift_ratio"],
            f"mean p95 of last {k} window(s) / first {k} window(s): {late} / {early} ms",
        ),
    ]
    return {
        "kind": "soak",
        "passed": all(c.passed for c in checks),
        "users": int(steady["users"]),
        "duration_s": duration_s,
        "window_s": window_s,
        "p95_drift_ratio": drift,
        "overall": asdict(overall),
        "checks": [asdict(c) for c in checks],
        "windows": [{"index": i, **asdict(w)} for i, w in enumerate(windows)],
    }


# --------------------------------------------------------------------------
# Cold start: first request after idle
# --------------------------------------------------------------------------
def run_cold_start(
    client_factory: Callable[[], Any],
    profile: Dict[str, Any],
    sleep: Callable[[float], None] = time.sleep,
) -> tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    probe = profile["probe"]
    sleep(float(probe["idle_s"]))
    client = client_factory()  # new connection after the idle wait
    try:
        cold = []
        for path in probe["paths"]:
            status, ms = timed_get(client, path)
            cold.append({"path": path, "status": status, "latency_ms": ms})
        warm = []
        for _ in range(int(probe["warm_samples"])):
            for path in probe["paths"]:
                status, ms = timed_get(client, path)
                warm.append({"path": path, "status": status, "latency_ms": ms})
    finally:
        close = getattr(client, "close", None)
        if callable(close):
            close()
    return cold, warm


def evaluate_cold_start(
    cold: Sequence[Dict[str, Any]], warm: Sequence[Dict[str, Any]], profile: Dict[str, Any]
) -> Dict[str, Any]:
    thresholds = profile["thresholds"]
    per_path = []
    for item in cold:
        warm_ms = [w["latency_ms"] for w in warm if w["path"] == item["path"] and 200 <= w["status"] < 300]
        warm_p50 = percentile(warm_ms, 50)
        per_path.append(
            {
                **item,
                "warm_p50_ms": warm_p50,
                "cold_to_warm_ratio": round(item["latency_ms"] / warm_p50, 2) if warm_p50 else None,
            }
        )
    first = cold[0] if cold else None
    failed = [r for r in list(cold) + list(warm) if not 200 <= r["status"] < 300]
    slowest = max((c["latency_ms"] for c in cold), default=None)
    checks = [
        Check(
            "cold-start",
            "max_first_request_ms",
            thresholds["max_first_request_ms"],
            first["latency_ms"] if first else None,
            bool(first) and first["latency_ms"] <= thresholds["max_first_request_ms"],
            f"first request: GET {first['path']}" if first else "no request recorded",
        ),
        Check(
            "cold-start",
            "max_cold_request_ms",
            thresholds["max_cold_request_ms"],
            slowest,
            slowest is not None and slowest <= thresholds["max_cold_request_ms"],
        ),
        Check(
            "cold-start",
            "failed_requests",
            0,
            len(failed),
            not failed and bool(cold),
            ", ".join(f"{r['path']}={r['status']}" for r in failed[:5]),
        ),
    ]
    return {
        "kind": "cold-start",
        "passed": all(c.passed for c in checks),
        "idle_s": profile["probe"]["idle_s"],
        "first_request_ms": first["latency_ms"] if first else None,
        "paths": per_path,
        "checks": [asdict(c) for c in checks],
        "note": "A cold_to_warm_ratio near 1 means the target was not cold (another caller kept it warm).",
    }


# --------------------------------------------------------------------------
# Reporting
# --------------------------------------------------------------------------
def render_markdown(report: Dict[str, Any]) -> str:
    verdict = "PASSED" if report["passed"] else "FAILED"
    meta = report.get("metadata", {})
    lines = [
        f"## Load {report['kind']} ({meta.get('profile')}): {verdict}",
        "",
        f"Target `{meta.get('base_url')}`, revision `{meta.get('revision')}`.",
        "",
    ]
    if report["kind"] == "stress":
        if report["saturated"]:
            lines.append(f"Knee: no break up to {report['max_users']} users (the ramp ceiling).")
        else:
            lines.append(
                f"Knee: **{report['knee_users']} users**; broke at {report['broke_at_users']} users: "
                + "; ".join(report["break_reasons"])
            )
        lines.append(f"Peak throughput: {report['peak_rps']} RPS at {report['peak_rps_users']} users.")
        lines += [
            "",
            "| Users | Requests | Failure ratio | p50 ms | p95 ms | p99 ms | RPS | Broke |",
            "|---:|---:|---:|---:|---:|---:|---:|---|",
        ]
        for s in report["steps"]:
            lines.append(
                f"| {s['users']} | {s['requests']} | {s['failure_ratio']:.2%} | {s['p50_ms']} | "
                f"{s['p95_ms']} | {s['p99_ms']} | {s['rps']} | {'yes' if s['broke'] else 'no'} |"
            )
    elif report["kind"] == "soak":
        o = report["overall"]
        lines.append(
            f"{report['users']} users for {report['duration_s']} s; p95 drift ratio "
            f"{report['p95_drift_ratio']}; overall p95 {o['p95_ms']} ms, failure ratio "
            f"{o['failure_ratio']:.2%}, {o['requests']} requests."
        )
        lines += [
            "",
            "| Window | Requests | Failure ratio | p50 ms | p95 ms | p99 ms |",
            "|---:|---:|---:|---:|---:|---:|",
        ]
        for w in report["windows"]:
            lines.append(
                f"| {w['index']} | {w['requests']} | {w['failure_ratio']:.2%} | {w['p50_ms']} | "
                f"{w['p95_ms']} | {w['p99_ms']} |"
            )
    else:
        lines.append(f"Idle {report['idle_s']} s, then first request {report['first_request_ms']} ms.")
        lines += ["", "| Path | Status | Cold ms | Warm p50 ms | Cold/warm |", "|---|---:|---:|---:|---:|"]
        for p in report["paths"]:
            lines.append(
                f"| {p['path']} | {p['status']} | {p['latency_ms']} | {p['warm_p50_ms']} | {p['cold_to_warm_ratio']} |"
            )
    checks = report["checks"]
    failed = [c for c in checks if not c["passed"]]
    lines += ["", f"Threshold checks: {len(checks) - len(failed)}/{len(checks)} passed."]
    if failed:
        lines += ["", "| Metric | Threshold | Actual | Detail |", "|---|---:|---:|---|"]
        lines += [f"| {c['metric']} | {c['threshold']} | {c['actual']} | {c['detail']} |" for c in failed]
    return "\n".join(lines) + "\n"


def _write(path: Optional[str], text: str) -> None:
    if path:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        Path(path).write_text(text, encoding="utf-8")


def execute(
    profile_name: str, profile: Dict[str, Any], base_url: str, client_factory: Optional[Callable[[], Any]] = None
) -> Dict[str, Any]:
    timeout_s = float(profile.get("request_timeout_s", 30))
    factory = client_factory or make_http_client_factory(base_url, timeout_s)
    kind = profile["kind"]
    if kind == "stress":
        ramp = profile["ramp"]

        def run_step(users: int) -> Summary:
            samples, elapsed = run_load(
                factory, profile["requests"], users, float(ramp["step_duration_s"]), float(ramp.get("think_time_s", 0))
            )
            summary = summarize(samples, elapsed)
            print(
                f"stress: {users} users -> {summary.requests} req, p95 {summary.p95_ms} ms, "
                f"failures {summary.failure_ratio:.2%}",
                file=sys.stderr,
            )
            return summary

        report = run_stress(profile, run_step)
    elif kind == "soak":
        steady = profile["steady"]
        duration_s = float(steady["duration_s"])
        samples, _ = run_load(
            factory, profile["requests"], int(steady["users"]), duration_s, float(steady.get("think_time_s", 0))
        )
        report = evaluate_soak(samples, duration_s, profile)
    else:
        cold, warm = run_cold_start(factory, profile)
        report = evaluate_cold_start(cold, warm, profile)
    report["metadata"] = {
        "profile": profile_name,
        "base_url": base_url,
        "revision": os.environ.get("GITHUB_SHA", "local-unresolved"),
        "run_id": os.environ.get("GITHUB_RUN_ID", "local"),
        "evaluated_at": datetime.now(timezone.utc).isoformat(),
        "thresholds": profile["thresholds"],
    }
    return report


def _cmd_run(args: argparse.Namespace) -> int:
    try:
        profile = apply_duration(load_profile(Path(args.config), args.profile), args.duration_s)
        production_hosts = [DEFAULT_PRODUCTION_HOST, *(args.production_host or [])]
        base_url = validate_target(
            args.base_url, load_allowed_host_patterns(Path(args.hosts_config)), production_hosts, args.allow_production
        )
        planned = planned_duration_s(profile)
        if args.max_total_s is not None and planned > args.max_total_s:
            raise LoadConfigError(f"planned run of {planned:.0f} s exceeds --max-total-s {args.max_total_s:.0f}")
    except LoadConfigError as err:
        print(f"stress_soak: refused: {err}", file=sys.stderr)
        return 2
    plan = {
        "profile": args.profile,
        "kind": profile["kind"],
        "base_url": base_url,
        "planned_duration_s": round(planned, 1),
    }
    print(json.dumps(plan))
    if args.dry_run:
        return 0
    report = execute(args.profile, profile, base_url)
    _write(args.output_json, json.dumps(report, indent=2) + "\n")
    markdown = render_markdown(report)
    _write(args.output_markdown, markdown)
    print(markdown)
    return 0 if report["passed"] else 1


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--config", default=str(DEFAULT_CONFIG))
    parser.add_argument("--hosts-config", default=str(DEFAULT_HOSTS_CONFIG))
    sub = parser.add_subparsers(dest="command", required=True)
    run = sub.add_parser("run", help="Run a stress, soak or cold-start profile")
    run.add_argument("--profile", required=True)
    run.add_argument("--base-url", required=True)
    run.add_argument(
        "--duration-s", type=float, help="stress: seconds per ramp step; soak: total seconds; cold-start: idle seconds"
    )
    run.add_argument(
        "--allow-production",
        action="store_true",
        help="Allow the production host (the workflow sets it only on typed confirmation)",
    )
    run.add_argument(
        "--production-host",
        action="append",
        help=f"Extra production hostname to guard (always guarded: {DEFAULT_PRODUCTION_HOST})",
    )
    run.add_argument("--max-total-s", type=float, help="Refuse a plan longer than this many seconds")
    run.add_argument("--dry-run", action="store_true", help="Validate and print the plan; send nothing")
    run.add_argument("--output-json")
    run.add_argument("--output-markdown")
    run.set_defaults(func=_cmd_run)
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
