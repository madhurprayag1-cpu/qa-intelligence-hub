"""Unit tests for qa-engine/perf_gate.py (Locust threshold gate)."""

import json

import pytest

import perf_gate
from perf_gate import PerfGateError, evaluate, load_profile, parse_stats_csv

HEADER = (
    "Type,Name,Request Count,Failure Count,Median Response Time,Average Response Time,"
    "Min Response Time,Max Response Time,Average Content Size,Requests/s,Failures/s,"
    "50%,66%,75%,80%,90%,95%,98%,99%,99.9%,99.99%,100%"
)


def _row(name, requests, failures, p50, p95, p99, rps=1.0, method="GET"):
    return (
        f"{method},{name},{requests},{failures},{p50},{p50},1,{p99},100,{rps},0,"
        f"{p50},{p50},{p50},{p50},{p95},{p95},{p99},{p99},{p99},{p99},{p99}"
    )


def _write_csv(tmp_path, rows):
    path = tmp_path / "locust_stats.csv"
    path.write_text("\n".join([HEADER, *rows]) + "\n", encoding="utf-8")
    return path


def _write_config(tmp_path, profile):
    path = tmp_path / "thresholds.json"
    path.write_text(json.dumps({"schema_version": 1, "profiles": {"p": profile}}), encoding="utf-8")
    return path


PROFILE = {
    "load": {"users": 2, "spawn_rate": 1, "run_time": "5s"},
    "aggregate": {"min_requests": 10, "max_failure_ratio": 0.05, "max_p95_ms": 100},
    "endpoints": {"/search/flights": {"max_p95_ms": 50, "min_requests": 5}},
}


def test_all_thresholds_met_passes(tmp_path):
    csv_path = _write_csv(
        tmp_path,
        [
            _row("/search/flights", 20, 0, 10, 40, 60),
            _row("Aggregated", 20, 0, 10, 40, 60, method=""),
        ],
    )
    result = evaluate(parse_stats_csv(csv_path), "p", PROFILE)
    assert result.passed
    assert all(c.passed for c in result.checks)
    assert result.stats["/search/flights"]["p95_ms"] == 40.0


def test_endpoint_latency_breach_fails_with_actual_value(tmp_path):
    csv_path = _write_csv(
        tmp_path,
        [
            _row("/search/flights", 20, 0, 10, 75, 90),
            _row("Aggregated", 20, 0, 10, 75, 90, method=""),
        ],
    )
    result = evaluate(parse_stats_csv(csv_path), "p", PROFILE)
    assert not result.passed
    failed = [c for c in result.checks if not c.passed]
    assert [(c.target, c.metric, c.actual) for c in failed] == [("/search/flights", "max_p95_ms", 75.0)]


def test_failure_ratio_boundary(tmp_path):
    # 1/20 = 0.05 is exactly the limit (passes); 2/20 breaches it.
    at_limit = _write_csv(
        tmp_path,
        [
            _row("/search/flights", 20, 1, 10, 40, 60),
            _row("Aggregated", 20, 1, 10, 40, 60, method=""),
        ],
    )
    assert evaluate(parse_stats_csv(at_limit), "p", PROFILE).passed
    over = _write_csv(
        tmp_path,
        [
            _row("/search/flights", 20, 2, 10, 40, 60),
            _row("Aggregated", 20, 2, 10, 40, 60, method=""),
        ],
    )
    assert not evaluate(parse_stats_csv(over), "p", PROFILE).passed


def test_missing_endpoint_is_not_a_pass(tmp_path):
    csv_path = _write_csv(tmp_path, [_row("Aggregated", 20, 0, 10, 40, 60, method="")])
    result = evaluate(parse_stats_csv(csv_path), "p", PROFILE)
    assert not result.passed
    missing = [c for c in result.checks if c.target == "/search/flights"]
    assert missing and "missing evidence" in missing[0].detail


def test_zero_requests_fails_aggregate(tmp_path):
    csv_path = _write_csv(tmp_path, [_row("Aggregated", 0, 0, "N/A", "N/A", "N/A", rps=0, method="")])
    result = evaluate(parse_stats_csv(csv_path), "p", {"aggregate": {"max_p95_ms": 100}})
    assert not result.passed


def test_csv_without_aggregate_row_is_rejected(tmp_path):
    csv_path = _write_csv(tmp_path, [_row("/search/flights", 20, 0, 10, 40, 60)])
    with pytest.raises(PerfGateError, match="Aggregated"):
        parse_stats_csv(csv_path)


def test_config_rejects_unknown_keys_and_negative_values(tmp_path):
    with pytest.raises(PerfGateError, match="Unknown threshold keys"):
        load_profile(_write_config(tmp_path, {"aggregate": {"max_p90_ms": 1}}), "p")
    with pytest.raises(PerfGateError, match="non-negative"):
        load_profile(_write_config(tmp_path, {"aggregate": {"max_p95_ms": -1}}), "p")
    with pytest.raises(PerfGateError, match="not found"):
        load_profile(_write_config(tmp_path, PROFILE), "missing")


def test_repository_config_is_valid():
    profile = load_profile(perf_gate.DEFAULT_CONFIG, "nightly-smoke")
    assert profile["endpoints"], "nightly profile must gate individual endpoints"
    assert {"users", "spawn_rate", "run_time"} <= set(profile["load"])


def test_cli_exit_codes_and_reports(tmp_path, capsys):
    config = _write_config(tmp_path, PROFILE)
    good = _write_csv(
        tmp_path,
        [
            _row("/search/flights", 20, 0, 10, 40, 60),
            _row("Aggregated", 20, 0, 10, 40, 60, method=""),
        ],
    )
    out_json, out_md = tmp_path / "r.json", tmp_path / "r.md"
    code = perf_gate.main(
        [
            "--config",
            str(config),
            "check",
            "--stats-csv",
            str(good),
            "--profile",
            "p",
            "--output-json",
            str(out_json),
            "--output-markdown",
            str(out_md),
        ]
    )
    assert code == 0
    assert json.loads(out_json.read_text())["passed"] is True
    assert "PASSED" in out_md.read_text()

    assert (
        perf_gate.main(
            ["--config", str(config), "check", "--stats-csv", str(tmp_path / "missing.csv"), "--profile", "p"]
        )
        == 2
    )

    assert perf_gate.main(["--config", str(config), "load-args", "--profile", "p"]) == 0
    assert "run_time=5s" in capsys.readouterr().out


def test_profile_without_thresholds_is_rejected(tmp_path):
    with pytest.raises(PerfGateError, match="no thresholds"):
        load_profile(_write_config(tmp_path, {"load": PROFILE["load"]}), "p")
    csv_path = _write_csv(tmp_path, [_row("Aggregated", 20, 0, 10, 40, 60, method="")])
    assert not evaluate(parse_stats_csv(csv_path), "p", {}).passed
