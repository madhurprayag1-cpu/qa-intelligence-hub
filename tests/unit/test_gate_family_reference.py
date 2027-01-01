"""Unit controls for the inactive reference; no fixture is native release proof."""

import copy
import json
import xml.etree.ElementTree as ET

import pytest

from gate_family_reference import (
    CLASS,
    EVENT,
    PROPERTY,
    SOURCE,
    evaluate_raw_family,
    expected_matches,
    input_at_threshold,
    reference_cases,
)


NAME = "test_every_signal_exactly_at_threshold_passes[PRODUCTION_STRICT]"


def observation():
    return {
        "schema_version": 1,
        "fixture": "synthetic_gate_threshold",
        "case": NAME,
        "policy": "PRODUCTION_STRICT",
        "source": {"path": SOURCE, "line": 146},
        "calls": [
            {
                "input": input_at_threshold("PRODUCTION_STRICT"),
                "result": {
                    "passed": True,
                    "status": "PASSED",
                    "policy": "PRODUCTION_STRICT",
                    "pass_rate": 1.0,
                    "failure_rate": 0.0,
                    "violations": [],
                },
            }
        ],
    }


def test_reference_inventory_is_60_unique():
    assert len(reference_cases()) == 60
    assert sum(kind == "boundary" for _, kind, _ in reference_cases().values()) == 3
    assert sum(kind == "beyond" for _, kind, _ in reference_cases().values()) == 45
    assert sum(kind == "cli" for _, kind, _ in reference_cases().values()) == 12


@pytest.mark.parametrize("key,value", [("schema_version", True), ("policy", "DEV_PR_FAST"), ("case", "foreign")])
def test_observation_rejects_wrong_identity(key, value):
    obs = observation()
    assert expected_matches(NAME, obs)
    obs[key] = value
    assert not expected_matches(NAME, obs)


@pytest.mark.parametrize("field,val", [("rag_groundedness_score", 0.65), ("flaky_tests", 1), ("passed_tests", 99)])
def test_candidate_threshold_or_input_drift_rejected(field, val):
    obs = observation()
    obs["calls"][0]["input"][field] = val
    assert not expected_matches(NAME, obs)


def test_wrong_verdict_rejected():
    obs = observation()
    obs["calls"][0]["result"]["passed"] = False
    assert not expected_matches(NAME, obs)


def fixture_artifacts(tmp_path):
    obs = observation()
    root = ET.Element("testsuite")
    case = ET.SubElement(root, "testcase", classname=CLASS, name=NAME)
    props = ET.SubElement(case, "properties")
    ET.SubElement(props, "property", name=PROPERTY, value=json.dumps(obs))
    xml = tmp_path / "fixture.xml"
    ET.ElementTree(root).write(xml)
    node = SOURCE + "::" + NAME
    stages = [
        {"event": "stage", "nodeid": node, "junit_identity": [CLASS, NAME], "stage": stage, "outcome": "passed"}
        for stage in ("setup", "call", "teardown")
    ]
    rows = [
        stages[0],
        {"event": EVENT, "nodeid": node, "observation": copy.deepcopy(obs)},
        *stages[1:],
        {"event": "session_finish", "exitstatus": 0, "stage_reports": 3},
    ]
    return xml, rows


def evaluate_fixture(tmp_path, xml, rows):
    event_path = tmp_path / "fixture.jsonl"
    event_path.write_text(
        "".join(json.dumps({"schema_version": 1, "sequence": i, **row}) + "\n" for i, row in enumerate(rows, 1))
    )
    return evaluate_raw_family(xml, event_path)


def test_one_matching_fixture_cannot_prove_family(tmp_path):
    xml, rows = fixture_artifacts(tmp_path)
    outcome = evaluate_fixture(tmp_path, xml, rows)
    assert outcome["conformant"] == [NAME]
    assert len(outcome["blocked"]) == 59
    assert outcome["complete"] is False


@pytest.mark.parametrize("mode", ["missing", "duplicate", "mismatch", "late", "foreign", "failed", "gap"])
def test_native_observation_controls_fail_closed(tmp_path, mode):
    xml, rows = fixture_artifacts(tmp_path)
    if mode == "missing":
        rows.pop(1)
    elif mode == "duplicate":
        rows.insert(1, copy.deepcopy(rows[1]))
    elif mode == "mismatch":
        rows[1]["observation"]["calls"][0]["result"]["passed"] = False
    elif mode == "late":
        rows[1], rows[2] = rows[2], rows[1]
    elif mode == "foreign":
        rows[1]["nodeid"] += "foreign"
    elif mode == "failed":
        rows[-1]["exitstatus"] = 1
    elif mode == "gap":
        rows[1]["sequence"] = 6
    result = evaluate_fixture(tmp_path, xml, rows)
    assert result["conformant"] == []
    assert result["complete"] is False
