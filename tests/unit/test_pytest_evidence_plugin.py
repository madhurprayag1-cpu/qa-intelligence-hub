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
