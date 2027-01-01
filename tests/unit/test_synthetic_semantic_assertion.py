"""Real numeric and boolean expected/actual capture, including failing negative control."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "qa-engine"))
from semantic_assertion import assert_synthetic_equal  # noqa: E402


def test_explicit_synthetic_expected_actual(request):
    assert_synthetic_equal(12, 12, request=request)
    assert_synthetic_equal(True, True, request=request)
    with pytest.raises(TypeError):
        assert_synthetic_equal("private", "private", request=request)


def test_native_failure_is_not_suppressed_and_values_are_recorded(tmp_path):
    source = tmp_path / "test_example.py"
    source.write_text(
        "from semantic_assertion import assert_synthetic_equal\n"
        "def test_fail(request):\n    assert_synthetic_equal(13, 12, request=request)\n"
    )
    events_path = tmp_path / "events.jsonl"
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
            str(events_path),
            "-q",
            str(source),
        ],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=30,
        env={
            **os.environ,
            "PYTHONPATH": str(Path(__file__).resolve().parents[2] / "qa-engine"),
            "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1",
            "PYTEST_ADDOPTS": "",
            "PYTHONDONTWRITEBYTECODE": "1",
        },
    )
    assert result.returncode == 1
    events = [json.loads(line) for line in events_path.read_text().splitlines()]
    comparisons = [e for e in events if e["event"] == "synthetic_comparison"]
    assert len(comparisons) == 1
    assert (comparisons[0]["expected"], comparisons[0]["actual"], comparisons[0]["passed"]) == (12, 13, False)
    assert any(e.get("event") == "stage" and e.get("outcome") == "failed" for e in events)
