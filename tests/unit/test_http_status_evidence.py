import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from ci_evidence_snapshot import attach_events
from http_status_evidence import status_comparison


EXPL = "200 == 200\n +  where 200 = <Response [200 OK]>.status_code"
ORIG = "response.status_code == 200"


@pytest.fixture
def fixture_root(tmp_path):
    path = tmp_path / "tests" / "test_source.py"
    path.parent.mkdir()
    path.write_text(
        "def test_source():\n    assert response.status_code == 200\n    assert value == 200\n"
        "    assert response.status_code == 201\n    assert response.status_code == 200, 'detail'\n"
        "    assert 200 == response.status_code\n",
        encoding="utf-8",
    )
    return tmp_path


def proof(root: Path, *, source=None, file="tests/test_source.py", orig=ORIG, native=EXPL, passed=True):
    if source is None:
        source = {"path": "tests/test_source.py", "line": 2}
    return status_comparison(root, source, file, native_explanation=native, passed=passed, orig=orig)


def test_valid_proof(fixture_root):
    result = proof(fixture_root)
    assert result["expected"] == 200 and result["actual"] == 200 and result["passed"] is True


@pytest.mark.parametrize(
    "kwargs",
    [
        {"file": "tests/test_other.py"},
        {"source": {"path": "tests/test_source.py", "line": 3}},
        {"source": {"path": "tests/test_source.py", "line": 4}},
        {"source": {"path": "tests/test_source.py", "line": 5}},
        {"source": {"path": "tests/test_source.py", "line": 6}},
        {"source": {"path": "tests/test_source.py", "line": 999}},
        {"source": {"path": "tests/../tests/test_source.py", "line": 2}, "file": "tests/../tests/test_source.py"},
        {"orig": "response.status_code == 201"},
        {"orig": "value == 200"},
        {"orig": "response.status_code == 200 == 200"},
        {"orig": "response.status_code == 0xC8"},
        {"orig": "200 == response.status_code"},
        {"orig": "get_response().status_code == 200"},
        {"native": "200 == 200\n +  where 200 = <Response [200 OK secret-token]>.status_code"},
        {"native": "200 == 200\n +  where 200 = <Response [200 OK]>.status_code\n +  secret: abc"},
        {"native": "200 == 200\n +  where 201 = <Response [200 OK]>.status_code"},
        {"native": "200 == 200\n +  where 200 = <Response [201 Created]>.status_code"},
        {"native": "200 == 201\n +  where 200 = <Response [200 OK]>.status_code"},
        {"native": "200 == 200\n +  where 200 = namespace(status_code=200).status_code"},
        {"native": "200 == 200"},
        {"native": "200 == 200\n +  where 200 = <Response [200 OK]>.status_code\n"},
        {"native": "200 == 200", "passed": False},
        {"native": EXPL, "passed": False},
    ],
)
def test_skip_untrusted_or_ambiguous(fixture_root, kwargs):
    assert proof(fixture_root, **kwargs) is None


def test_native_positive_negative_control_and_snapshot(tmp_path):
    root = Path(__file__).resolve().parents[2]
    tests = tmp_path / "tests"
    tests.mkdir()
    source = tests / "test_native.py"
    source.write_text(
        "from httpx import Response\n"
        "def test_positive():\n    response = Response(200)\n    assert response.status_code == 200\n"
        "def test_negative():\n    response = Response(503)\n    assert response.status_code == 200\n",
        encoding="utf-8",
    )
    events = tmp_path / "native.jsonl"
    env = {
        **os.environ,
        "PYTHONPATH": str(root / "qa-engine"),
        "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1",
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTEST_ADDOPTS": "",
    }
    command = [
        sys.executable,
        "-m",
        "pytest",
        "-q",
        "-p",
        "pytest_evidence_plugin",
        "-p",
        "no:cacheprovider",
        "-o",
        "enable_assertion_pass_hook=true",
        "--case-evidence",
    ]
    result = subprocess.run(
        [*command, str(events), str(source)], cwd=tmp_path, env=env, capture_output=True, text=True, timeout=30
    )
    assert result.returncode == 1
    rows = [json.loads(row) for row in events.read_text().splitlines()]
    comparisons = [row for row in rows if row["event"] == "http_status_comparison"]
    assert [(row["expected"], row["actual"], row["passed"], row["source"]["line"]) for row in comparisons] == [
        (200, 200, True, 4),
        (200, 503, False, 7),
    ]
    records = [
        {"_event_key": ["tests.test_native", "test_positive"], "status": "PASS"},
        {"_event_key": ["tests.test_native", "test_negative"], "status": "FAIL"},
    ]
    attach_events(records, events, "pytest")
    for record in records:
        assert record["semantic_proof_status"] == "partial"
    proofs = [
        next(p for p in record["proof_items"] if p["description"].startswith("Native HTTP")) for record in records
    ]
    assert [(p["expected"], p["actual"]) for p in proofs] == [("200", "200"), ("200", "503")]

    # Even a custom comparison hook returning no replacement disables this
    # narrow native proof path, keeping the ordinary runner evidence intact.
    (tmp_path / "custom_comparison.py").write_text(
        "def pytest_assertrepr_compare(config, op, left, right):\n    return None\n", encoding="utf-8"
    )
    custom_events = tmp_path / "custom.jsonl"
    custom = subprocess.run(
        [*command, str(custom_events), "-p", "custom_comparison", str(source)],
        cwd=tmp_path,
        env={**env, "PYTHONPATH": os.pathsep.join([str(root / "qa-engine"), str(tmp_path)])},
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert custom.returncode == 1
    custom_rows = [json.loads(row) for row in custom_events.read_text().splitlines()]
    assert not any(row["event"] == "http_status_comparison" for row in custom_rows)
    assert any(row["event"] == "assertion_pass" for row in custom_rows)
