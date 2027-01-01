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
        "source": {"path": SOURCE, "line": 157},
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
    opaque = {"bytes": 0, "opaque_hmac_sha256": "a" * 64}
    stages = [
        {
            "event": "stage",
            "nodeid": node,
            "junit_identity": [CLASS, NAME],
            "stage": stage,
            "outcome": "passed",
            "source": {"path": SOURCE, "line": 152},
            "duration_seconds": 0.01,
            "assertion_pass_events_since_previous_stage": 5 if stage == "call" else 0,
            "captured": {k: opaque.copy() for k in ("stdout", "stderr", "log")},
        }
        for stage in ("setup", "call", "teardown")
    ]
    assertions = [
        {
            "event": "assertion_pass",
            "nodeid": node,
            "source": {"path": SOURCE, "line": line},
            "assertion_line": line,
            "expression": opaque.copy(),
            "evaluated_explanation": opaque.copy(),
        }
        for line in range(158, 163)
    ]
    rows = [
        stages[0],
        {"event": EVENT, "nodeid": node, "observation": copy.deepcopy(obs)},
        *assertions,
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
        rows[1], rows[-2] = rows[-2], rows[1]
    elif mode == "foreign":
        rows[1]["nodeid"] += "foreign"
    elif mode == "failed":
        rows[-1]["exitstatus"] = 1
    elif mode == "gap":
        rows[1]["sequence"] = 6
    result = evaluate_fixture(tmp_path, xml, rows)
    assert result["conformant"] == []
    assert result["complete"] is False


@pytest.mark.parametrize("bad_line", [1, 152, 173, 687, 691])
def test_exact_observation_callsite_required(bad_line):
    obs = observation()
    obs["source"]["line"] = bad_line
    assert not expected_matches(NAME, obs)


@pytest.mark.parametrize(
    "mode",
    [
        "stage_line",
        "stage_source_missing",
        "expected_failure_false",
        "expected_failure_zero",
        "stage_duration_bool",
        "stage_unknown_field",
        "early_finish",
        "unknown_event",
        "family_subtest",
        "assertion_line",
        "missing_assertion",
        "count_mismatch",
        "assertion_spoof",
    ],
)
def test_runner_schema_and_source_spoof_rejected(tmp_path, mode):
    xml, rows = fixture_artifacts(tmp_path)
    if mode == "stage_line":
        rows[0]["source"]["line"] = 153
    elif mode == "stage_source_missing":
        rows[0].pop("source")
    elif mode == "expected_failure_false":
        rows[0]["expected_failure"] = False
    elif mode == "expected_failure_zero":
        rows[0]["expected_failure"] = 0
    elif mode == "stage_duration_bool":
        rows[0]["duration_seconds"] = True
    elif mode == "stage_unknown_field":
        rows[0]["bad"] = True
    elif mode == "early_finish":
        rows.insert(1, copy.deepcopy(rows[-1]))
    elif mode == "unknown_event":
        rows.insert(1, {"event": "invented", "nodeid": rows[0]["nodeid"]})
    elif mode == "family_subtest":
        subtest = copy.deepcopy(rows[0])
        subtest["event"] = "subtest"
        rows.insert(1, subtest)
        rows[-1]["stage_reports"] += 1
    elif mode == "assertion_line":
        rows[2]["source"]["line"] = 1
        rows[2]["assertion_line"] = 1
    elif mode == "missing_assertion":
        rows.pop(2)
    elif mode == "count_mismatch":
        rows[-3]["assertion_pass_events_since_previous_stage"] = 4
    elif mode == "assertion_spoof":
        rows[2]["expression"]["opaque_hmac_sha256"] = "bad"
    result = evaluate_fixture(tmp_path, xml, rows)
    assert result["conformant"] == []
    assert result["complete"] is False


def test_matching_junit_and_native_source_spoof_rejected(tmp_path):
    xml, rows = fixture_artifacts(tmp_path)
    root = ET.parse(xml)
    prop = root.find("testcase/properties/property")
    spoofed = observation()
    spoofed["source"]["line"] = 173
    prop.set("value", json.dumps(spoofed))
    root.write(xml)
    rows[1]["observation"] = spoofed
    result = evaluate_fixture(tmp_path, xml, rows)
    assert result["conformant"] == []
    assert result["complete"] is False


def test_cli_success_and_first_call_failure_have_distinct_pinned_sources():
    name = "test_cli_rag_flag_boundary_per_policy[PRODUCTION_STRICT---rag-score-min_rag_groundedness]"
    args = ["--policy", "PRODUCTION_STRICT", "--total", "10", "--passed", "10", "--failed", "0", "--rag-score"]
    obs = {
        "schema_version": 1,
        "fixture": "synthetic_gate_threshold",
        "case": name,
        "policy": "PRODUCTION_STRICT",
        "source": {"path": SOURCE, "line": 691},
        "calls": [{"args": [*args, "0.85"], "exit": 0}, {"args": [*args, "0.84"], "exit": 1}],
    }
    assert expected_matches(name, obs)
    obs["source"]["line"] = 687
    assert not expected_matches(name, obs)
    obs["calls"] = [{"args": [*args, "0.85"], "exit": 1}]
    assert not expected_matches(name, obs)


def test_huge_native_duration_rejects_without_exception(tmp_path):
    xml, rows = fixture_artifacts(tmp_path)
    rows[0]["duration_seconds"] = 10**400
    result = evaluate_fixture(tmp_path, xml, rows)
    assert result["conformant"] == []
    assert result["complete"] is False


def test_missing_native_artifact_rejects_without_exception(tmp_path):
    result = evaluate_raw_family(tmp_path / "absent.xml", tmp_path / "absent.jsonl")
    assert result["conformant"] == []
    assert result["complete"] is False
