"""Contract tests for the synthetic authorization observation (not policy approval)."""

import json

import httpx
import pytest

from tests.security.authz_matrix_evidence import make_authz_observation


def test_observation_keeps_actual_status_and_only_reviewable_synthetic_labels():
    response = httpx.Response(404, json={"detail": "private sentinel", "credential": "never publish"})
    value = make_authz_observation(
        mode="edge",
        route_key="GET /bookings/{booking_id}",
        identity="anonymous",
        response=response,
        expected_allowed=False,
        denied=False,
    )
    assert value == {
        "schema_version": 1,
        "fixture": "synthetic_authz_matrix",
        "mode": "edge",
        "route_template": "GET /bookings/{booking_id}",
        "identity_label": "anonymous",
        "http_status": 404,
        "edge_not_found_shape": False,
        "expected_allowed": False,
        "observed_not_denied": True,
    }
    assert "private sentinel" not in json.dumps(value)
    assert "never publish" not in json.dumps(value)


@pytest.mark.parametrize(
    ("response", "expected"),
    [
        (httpx.Response(404, json={"detail": "Not found"}), True),
        (httpx.Response(404, content=b"unknown non-JSON body"), False),
        (httpx.Response(403, json={"detail": "hidden"}), None),
    ],
)
def test_only_exact_known_edge_404_shape_is_reported_as_match(response, expected):
    value = make_authz_observation(
        mode="edge",
        route_key="GET /bookings/{booking_id}",
        identity="anonymous",
        response=response,
        expected_allowed=False,
        denied=True,
    )
    assert value["edge_not_found_shape"] is expected
    assert value["http_status"] == response.status_code


@pytest.mark.parametrize(
    "overrides",
    [
        {"mode": "production"},
        {"route_key": "GET /bookings/actual-record-id"},
        {"identity": "private@example.test"},
        {"identity": "other_passenger"},
        {"response": httpx.Response(999)},
        {"denied": 1},
    ],
)
def test_unknown_labels_status_and_non_boolean_outcomes_are_rejected(overrides):
    kwargs = {
        "mode": "edge",
        "route_key": "GET /bookings/{booking_id}",
        "identity": "anonymous",
        "response": httpx.Response(403),
        "expected_allowed": False,
        "denied": True,
    }
    kwargs.update(overrides)
    with pytest.raises((ValueError, TypeError)):
        make_authz_observation(**kwargs)


def test_native_property_and_failed_comparison_remain_correlated(tmp_path):
    """A real nested pytest failure must retain the observed status and operands."""
    import os
    from pathlib import Path
    import subprocess
    import sys
    import xml.etree.ElementTree as ET

    root = Path(__file__).resolve().parents[2]
    source = tmp_path / "tests" / "security" / "test_mismatch.py"
    source.parent.mkdir(parents=True)
    source.write_text(
        "import httpx\n"
        "from tests.security.authz_matrix_evidence import record_authz_observation, record_authz_comparison\n"
        "def test_mismatch(request):\n"
        "    record_authz_observation(request, mode='edge', route_key='GET /health', identity='anonymous', "
        "response=httpx.Response(200, json={'private': 'withhold'}), expected_allowed=False, denied=False)\n"
        "    record_authz_comparison(request, actual=True, expected=False)\n"
        "    assert False, 'Intentional negative control'\n"
    )
    xml_path = tmp_path / "report.xml"
    events_path = tmp_path / "events.jsonl"
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "-c",
            os.devnull,
            "--rootdir",
            str(tmp_path),
            "-q",
            "-p",
            "pytest_evidence_plugin",
            "-o",
            "enable_assertion_pass_hook=true",
            "--case-evidence",
            str(events_path),
            "--junitxml",
            str(xml_path),
            str(source),
        ],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=30,
        env={
            **os.environ,
            "PYTHONPATH": os.pathsep.join((str(root), str(root / "qa-engine"))),
            "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1",
            "PYTEST_ADDOPTS": "",
            "PYTHONDONTWRITEBYTECODE": "1",
        },
    )
    assert result.returncode == 1, result.stdout + result.stderr
    report = ET.fromstring(xml_path.read_text())
    assert len(report.findall(".//testcase/failure")) == 1
    properties = report.findall('.//property[@name="qa_authz_observation_v1"]')
    assert len(properties) == 1
    observation = json.loads(properties[0].attrib["value"])
    assert (observation["http_status"], observation["expected_allowed"], observation["observed_not_denied"]) == (
        200,
        False,
        True,
    )
    assert observation["source"] == {"path": "tests/security/test_mismatch.py", "line": 4}
    assert "withhold" not in properties[0].attrib["value"]
    events = [json.loads(line) for line in events_path.read_text().splitlines()]
    comparisons = [e for e in events if e.get("event") == "synthetic_comparison"]
    assert len(comparisons) == 1
    assert (comparisons[0]["expected"], comparisons[0]["actual"], comparisons[0]["passed"]) == (False, True, False)
    assert comparisons[0]["source"] == {"path": "tests/security/test_mismatch.py", "line": 5}
    assert any(
        e.get("event") == "stage"
        and e.get("stage") == "call"
        and e.get("outcome") == "failed"
        and e.get("nodeid") == comparisons[0]["nodeid"]
        for e in events
    )
