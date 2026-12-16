"""Performance threshold gate for Locust results.

Reads the ``<prefix>_stats.csv`` file that ``locust --csv <prefix>`` writes and
checks it against a profile in ``.qa/perf-thresholds.json``. Each threshold is
optional; an endpoint that has thresholds but produced no requests fails,
because missing evidence is not a pass (AI Governance Addendum).

Usage (see ``.github/workflows/nightly-performance.yml``)::

    python qa-engine/perf_gate.py load-args --profile nightly-smoke
    python qa-engine/perf_gate.py check --stats-csv perf/locust_stats.csv \\
        --profile nightly-smoke --output-json perf-report.json \\
        --output-markdown perf-summary.md

Exit codes for ``check``: 0 all thresholds met, 1 a threshold breached or
evidence missing, 2 bad input (unreadable CSV or config).
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import sys
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

DEFAULT_CONFIG = Path(__file__).resolve().parent.parent / ".qa" / "perf-thresholds.json"
AGGREGATE_ROW = "Aggregated"
SUPPORTED_SCHEMA = 1
# Locust CSV column for each percentile threshold key.
PERCENTILE_COLUMNS = {"max_p50_ms": "50%", "max_p95_ms": "95%", "max_p99_ms": "99%"}
KNOWN_KEYS = set(PERCENTILE_COLUMNS) | {"max_failure_ratio", "min_requests", "min_rps"}


class PerfGateError(ValueError):
    """Input that cannot be evaluated (bad config or stats file)."""


@dataclass
class EndpointStats:
    name: str
    requests: int
    failures: int
    rps: float
    percentiles: Dict[str, Optional[float]]

    @property
    def failure_ratio(self) -> float:
        return self.failures / self.requests if self.requests else 0.0


@dataclass
class Check:
    target: str
    metric: str
    threshold: float
    actual: Optional[float]
    passed: bool
    detail: str = ""


@dataclass
class GateResult:
    profile: str
    passed: bool
    checks: List[Check] = field(default_factory=list)
    stats: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    metadata: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "profile": self.profile,
            "passed": self.passed,
            "failed_checks": sum(1 for c in self.checks if not c.passed),
            "checks": [asdict(c) for c in self.checks],
            "stats": self.stats,
            "metadata": self.metadata,
        }


def load_profile(config_path: Path, profile: str) -> Dict[str, Any]:
    try:
        config = json.loads(Path(config_path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as err:
        raise PerfGateError(f"Cannot read threshold config {config_path}: {err}") from err
    if config.get("schema_version") != SUPPORTED_SCHEMA:
        raise PerfGateError(f"Unsupported schema_version in {config_path}")
    profiles = config.get("profiles") or {}
    if profile not in profiles:
        raise PerfGateError(f"Profile '{profile}' not found; available: {sorted(profiles)}")
    selected = profiles[profile]
    if not selected.get("aggregate") and not selected.get("endpoints"):
        raise PerfGateError(f"Profile '{profile}' defines no thresholds; a gate with no criteria cannot pass")
    for target, rules in [("aggregate", selected.get("aggregate", {}))] + list(
        (selected.get("endpoints") or {}).items()
    ):
        unknown = set(rules) - KNOWN_KEYS
        if unknown:
            raise PerfGateError(f"Unknown threshold keys for {target}: {sorted(unknown)}")
        for key, value in rules.items():
            if not isinstance(value, (int, float)) or isinstance(value, bool) or value < 0:
                raise PerfGateError(f"Threshold {target}.{key} must be a non-negative number")
    return selected


def _number(value: str) -> Optional[float]:
    if value in ("", "N/A", None):
        return None
    try:
        return float(value)
    except ValueError as err:
        raise PerfGateError(f"Non-numeric value in stats CSV: {value!r}") from err


def parse_stats_csv(path: Path) -> Dict[str, EndpointStats]:
    try:
        with Path(path).open(newline="", encoding="utf-8") as handle:
            rows = list(csv.DictReader(handle))
    except OSError as err:
        raise PerfGateError(f"Cannot read Locust stats CSV {path}: {err}") from err
    if not rows or "Name" not in rows[0]:
        raise PerfGateError(f"{path} is not a Locust stats CSV")
    stats: Dict[str, EndpointStats] = {}
    for row in rows:
        name = row["Name"]
        stats[name] = EndpointStats(
            name=name,
            requests=int(_number(row["Request Count"]) or 0),
            failures=int(_number(row["Failure Count"]) or 0),
            rps=_number(row["Requests/s"]) or 0.0,
            percentiles={col: _number(row.get(col, "")) for col in PERCENTILE_COLUMNS.values()},
        )
    if AGGREGATE_ROW not in stats:
        raise PerfGateError(f"{path} has no '{AGGREGATE_ROW}' row")
    return stats


def _check_target(target: str, rules: Dict[str, float], entry: Optional[EndpointStats]) -> List[Check]:
    if entry is None or entry.requests == 0:
        return [
            Check(
                target,
                "requests",
                rules.get("min_requests", 1),
                0,
                False,
                "No requests recorded: missing evidence is not a pass",
            )
        ]
    checks: List[Check] = []
    for key, threshold in rules.items():
        if key == "min_requests":
            actual: Optional[float] = entry.requests
            passed = actual >= threshold
        elif key == "min_rps":
            actual = round(entry.rps, 3)
            passed = actual >= threshold
        elif key == "max_failure_ratio":
            actual = round(entry.failure_ratio, 4)
            passed = actual <= threshold
        else:
            actual = entry.percentiles.get(PERCENTILE_COLUMNS[key])
            passed = actual is not None and actual <= threshold
        detail = "" if actual is not None else "Percentile not reported"
        checks.append(Check(target, key, threshold, actual, passed, detail))
    return checks


def evaluate(stats: Dict[str, EndpointStats], profile_name: str, profile: Dict[str, Any]) -> GateResult:
    checks = _check_target(AGGREGATE_ROW, profile.get("aggregate", {}), stats.get(AGGREGATE_ROW))
    for endpoint, rules in (profile.get("endpoints") or {}).items():
        checks.extend(_check_target(endpoint, rules, stats.get(endpoint)))
    if not checks:
        checks.append(Check("profile", "thresholds", 1, 0, False, "No thresholds evaluated"))
    return GateResult(
        profile=profile_name,
        passed=all(c.passed for c in checks),
        checks=checks,
        stats={
            name: {
                "requests": s.requests,
                "failures": s.failures,
                "failure_ratio": round(s.failure_ratio, 4),
                "rps": round(s.rps, 3),
                "p50_ms": s.percentiles["50%"],
                "p95_ms": s.percentiles["95%"],
                "p99_ms": s.percentiles["99%"],
            }
            for name, s in stats.items()
        },
        metadata={
            "revision": os.environ.get("GITHUB_SHA", "local-unresolved"),
            "run_id": os.environ.get("GITHUB_RUN_ID", "local"),
            "evaluated_at": datetime.now(timezone.utc).isoformat(),
            "load": profile.get("load", {}),
        },
    )


def render_markdown(result: GateResult) -> str:
    verdict = "PASSED" if result.passed else "FAILED"
    lines = [
        f"## Nightly performance smoke: {verdict}",
        "",
        f"Profile `{result.profile}`, revision `{result.metadata.get('revision')}`, "
        f"load {json.dumps(result.metadata.get('load', {}))}.",
        "",
        "| Endpoint | Requests | Failure ratio | p50 ms | p95 ms | p99 ms | RPS |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for name, s in result.stats.items():
        lines.append(
            f"| {name} | {s['requests']} | {s['failure_ratio']:.2%} | {s['p50_ms']} | "
            f"{s['p95_ms']} | {s['p99_ms']} | {s['rps']} |"
        )
    failed = [c for c in result.checks if not c.passed]
    lines += ["", f"Threshold checks: {len(result.checks) - len(failed)}/{len(result.checks)} passed."]
    if failed:
        lines += ["", "| Target | Metric | Threshold | Actual | Detail |", "|---|---|---:|---:|---|"]
        lines += [f"| {c.target} | {c.metric} | {c.threshold} | {c.actual} | {c.detail} |" for c in failed]
    return "\n".join(lines) + "\n"


def _cmd_check(args: argparse.Namespace) -> int:
    try:
        profile = load_profile(Path(args.config), args.profile)
        result = evaluate(parse_stats_csv(Path(args.stats_csv)), args.profile, profile)
    except PerfGateError as err:
        print(f"perf_gate: {err}", file=sys.stderr)
        return 2
    if args.output_json:
        Path(args.output_json).parent.mkdir(parents=True, exist_ok=True)
        Path(args.output_json).write_text(json.dumps(result.to_dict(), indent=2) + "\n", encoding="utf-8")
    markdown = render_markdown(result)
    if args.output_markdown:
        Path(args.output_markdown).parent.mkdir(parents=True, exist_ok=True)
        Path(args.output_markdown).write_text(markdown, encoding="utf-8")
    print(markdown)
    return 0 if result.passed else 1


def _cmd_load_args(args: argparse.Namespace) -> int:
    """Print the profile's load settings as KEY=value lines for $GITHUB_OUTPUT."""
    try:
        load = load_profile(Path(args.config), args.profile).get("load", {})
    except PerfGateError as err:
        print(f"perf_gate: {err}", file=sys.stderr)
        return 2
    for key in ("users", "spawn_rate", "run_time"):
        if key not in load:
            print(f"perf_gate: profile '{args.profile}' load.{key} is missing", file=sys.stderr)
            return 2
        print(f"{key}={load[key]}")
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--config", default=str(DEFAULT_CONFIG))
    sub = parser.add_subparsers(dest="command", required=True)
    check = sub.add_parser("check", help="Check Locust stats against a threshold profile")
    check.add_argument("--stats-csv", required=True)
    check.add_argument("--profile", default="nightly-smoke")
    check.add_argument("--output-json")
    check.add_argument("--output-markdown")
    check.set_defaults(func=_cmd_check)
    load_args = sub.add_parser("load-args", help="Print the profile's Locust load settings")
    load_args.add_argument("--profile", default="nightly-smoke")
    load_args.set_defaults(func=_cmd_load_args)
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
