import json
import os
import subprocess
import sys
from pathlib import Path


def test_real_pass_failure_events_are_bound_and_redacted(tmp_path):
    root = Path(__file__).resolve().parents[2]
    source = tmp_path / "test_sample.py"
    source.write_text(
        """def test_pass():
    value = "PRIVATE_SENTINEL_6B"
    print(value)
    assert value.startswith("PRIVATE")

def test_fail():
    value = "SECRET_SENTINEL_F7"
    assert value == "OTHER"
""",
        encoding="utf-8",
    )
    evidence = tmp_path / "events.jsonl"
    env = {
        **os.environ,
        "PYTHONPATH": str(root / "qa-engine"),
        "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1",
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTEST_ADDOPTS": "",
    }
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "-p",
            "pytest_evidence_plugin",
            "-o",
            "enable_assertion_pass_hook=true",
            "--case-evidence",
            str(evidence),
            "-q",
            str(source),
        ],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 1
    raw = evidence.read_text(encoding="utf-8")
    assert "PRIVATE_SENTINEL_6B" not in raw and "SECRET_SENTINEL_F7" not in raw
    events = [json.loads(line) for line in raw.splitlines()]
    stage = {(event["nodeid"], event["stage"]): event for event in events if event["event"] == "stage"}
    passed = stage[("test_sample.py::test_pass", "call")]
    failed = stage[("test_sample.py::test_fail", "call")]
    assert passed["outcome"] == "passed" and passed["assertion_pass_events_since_previous_stage"] == 1
    assert passed["junit_identity"] == ["test_sample", "test_pass"]
    assert passed["captured"]["stdout"]["bytes"] > 0
    assert failed["outcome"] == "failed" and failed["failure"]["diagnostic"]["bytes"] > 0
    assert any(e["event"] == "assertion_pass" and e["nodeid"] == "test_sample.py::test_pass" for e in events)
    assert events[-1]["event"] == "session_finish" and events[-1]["stage_reports"] == 6


def test_native_synthetic_scalar_assertions_publish_actual_and_expected_only_when_opted_in(tmp_path):
    root = Path(__file__).resolve().parents[2]
    (tmp_path / "tests").mkdir()
    source = tmp_path / "tests" / "test_sample.py"
    source.write_text(
        """def test_pass():
    observed = 12
    assert observed == 12  # qa-evidence: synthetic scalar
    flag = True
    assert flag == True  # qa-evidence: synthetic scalar
    unmarked = 987654
    assert unmarked == 987654
    confidential = "PRIVATE_SENTINEL"
    assert confidential == "PRIVATE_SENTINEL"  # qa-evidence: synthetic scalar
    class EqualOnce:
        calls = 0
        def __eq__(self, other):
            self.calls += 1
            return self.calls == 1
        def __repr__(self):
            return "12"
    not_a_scalar = EqualOnce()
    assert not_a_scalar == 12  # qa-evidence: synthetic scalar
    assert not_a_scalar.calls == 1
    assert flag == 1  # qa-evidence: synthetic scalar
    negative = -1
    assert negative == -1  # qa-evidence: synthetic scalar
    assert observed == 12, "PRIVATE_DIAGNOSTIC"  # qa-evidence: synthetic scalar

def test_fail():
    observed = 13
    assert observed == 12  # qa-evidence: synthetic scalar

def test_frame_changed_during_unwind():
    observed = 13
    try:
        assert observed == 12  # qa-evidence: synthetic scalar
    finally:
        observed = 12
""",
        encoding="utf-8",
    )
    evidence = tmp_path / "events.jsonl"
    env = {
        **os.environ,
        "PYTHONPATH": str(root / "qa-engine"),
        "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1",
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTEST_ADDOPTS": "",
    }
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "-p",
            "pytest_evidence_plugin",
            "-o",
            "enable_assertion_pass_hook=true",
            "--case-evidence",
            str(evidence),
            "-q",
            str(source),
        ],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )
    raw = evidence.read_text(encoding="utf-8")
    assert "PRIVATE_SENTINEL" not in raw and "PRIVATE_DIAGNOSTIC" not in raw
    assert result.returncode == 1
    assert "2 failed, 1 passed" in result.stdout
    events = [json.loads(line) for line in raw.splitlines()]
    comparisons = [
        event
        for event in events
        if event["event"] == "synthetic_comparison" and event["comparison"] == "typed_equality"
    ]
    unavailable = [
        event for event in events if event["event"] == "synthetic_comparison" and event["comparison"] == "unavailable"
    ]
    assert [event["source"]["line"] for event in unavailable] == [9, 18, 20, 22, 23, 32]
    assert all("actual" not in event and "expected" not in event and "passed" not in event for event in unavailable)
    assert [(e["actual"], e["expected"], e["passed"]) for e in comparisons] == [
        (12, 12, True),
        (True, True, True),
        (13, 12, False),
    ]
    assert type(comparisons[1]["actual"]) is bool and type(comparisons[1]["expected"]) is bool
    assert all(e["comparison"] == "typed_equality" for e in comparisons)
    assert [e["source"] for e in comparisons] == [
        {"path": "tests/test_sample.py", "line": 3},
        {"path": "tests/test_sample.py", "line": 5},
        {"path": "tests/test_sample.py", "line": 27},
    ]

    # Use the actual native runner events, not a manually constructed proof.
    from ci_evidence_snapshot import attach_events

    records = [
        {"_event_key": ["tests.test_sample", "test_pass"], "status": "PASS"},
        {"_event_key": ["tests.test_sample", "test_fail"], "status": "FAIL"},
    ]
    attach_events(records, evidence, "pytest")
    assert [record["semantic_proof_status"] for record in records] == ["partial", "partial"]
    for record, expected_pairs in zip(records, [[("12", "12"), ("true", "true")], [("12", "13")]], strict=True):
        pairs = [
            (item["expected"], item["actual"])
            for item in record["proof_items"]
            if item["description"].startswith("Synthetic typed equality:")
        ]
        assert pairs == expected_pairs

    # A custom formatter can provide arbitrary text; do not treat that as
    # independent native explanation, even if the formatter returns None.
    (tmp_path / "custom_comparison.py").write_text(
        "def pytest_assertrepr_compare(config, op, left, right):\n    return None\n", encoding="utf-8"
    )
    custom_evidence = tmp_path / "custom.jsonl"
    custom = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "-p",
            "pytest_evidence_plugin",
            "-p",
            "custom_comparison",
            "-o",
            "enable_assertion_pass_hook=true",
            "--case-evidence",
            str(custom_evidence),
            "-q",
            str(source),
        ],
        cwd=tmp_path,
        env={**env, "PYTHONPATH": os.pathsep.join([str(root / "qa-engine"), str(tmp_path)])},
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert custom.returncode == 1
    custom_rows = [json.loads(line) for line in custom_evidence.read_text().splitlines()]
    custom_proofs = [row for row in custom_rows if row["event"] == "synthetic_comparison"]
    assert len(custom_proofs) == 9
    assert all(
        row["comparison"] == "unavailable" and "actual" not in row and "expected" not in row for row in custom_proofs
    )
    assert any(row["event"] == "assertion_pass" for row in custom_rows)
