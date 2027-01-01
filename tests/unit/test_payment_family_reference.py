"""Independent local reference controls; no protected attestation."""

import copy
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "qa-engine"))
from payment_family_reference import EXPECTED, verify_case  # noqa: E402


@pytest.mark.parametrize("case", tuple(EXPECTED))
def test_reference_accepts_exact_case(case):
    assert verify_case(case, copy.deepcopy(EXPECTED[case]))


def test_co_drift_equality_is_not_independent_proof():
    case = "test_lost_payment_ack_retry_preserves_one_charge[same-instance]"
    stages = copy.deepcopy(EXPECTED[case])
    for stage in stages:
        for key in ("booking_cents", "ledger_cents", "total_cents"):
            if key in stage["values"]:
                stage["values"][key] = 25000
    assert stages[0]["values"]["total_cents"] == stages[2]["values"]["ledger_cents"]
    assert not verify_case(case, stages)


@pytest.mark.parametrize("change", ["missing", "duplicate", "line", "wrong_type", "extra", "identity", "ack", "order"])
def test_malformed_or_incomplete_case_rejects(change):
    case = "test_lost_payment_ack_retry_preserves_one_charge[same-instance]"
    stages = copy.deepcopy(EXPECTED[case])
    if change == "missing":
        stages.pop()
    elif change == "duplicate":
        stages.append(stages[-1])
    elif change == "line":
        stages[0]["line"] += 1
    elif change == "wrong_type":
        stages[0]["values"]["total_cents"] = 24999.0
    elif change == "extra":
        stages[0]["values"]["extra"] = True
    elif change == "identity":
        stages[-1]["values"]["same_as_original"] = False
    elif change == "ack":
        stages[1]["values"]["completed"] = False
    else:
        stages[1], stages[2] = stages[2], stages[1]
    assert not verify_case(case, stages)


def _junit(tmp_path):
    import xml.etree.ElementTree as ET
    import json

    suite = ET.Element("testsuite")
    for case, stages in EXPECTED.items():
        node = ET.SubElement(
            suite, "testcase", {"classname": "tests.resilience.test_payment_idempotency", "name": case}
        )
        props = ET.SubElement(node, "properties")
        for stage in stages:
            ET.SubElement(props, "property", {"name": "payment_family_v1", "value": json.dumps(stage)})
    return suite, tmp_path / "native.xml"


@pytest.mark.parametrize(
    "change",
    [
        "missing_case",
        "duplicate_case",
        "wrong_source",
        "wrong_sha",
        "native_failed",
        "duplicate_json",
        "missing_stage",
        "wrong_line",
        "unknown_stage",
    ],
)
def test_raw_junit_rejects_invalid_provenance_or_evidence(tmp_path, change):
    import hashlib
    import xml.etree.ElementTree as ET

    from payment_family_reference import CAPTURE_BLOB, verify_junit

    suite, path = _junit(tmp_path)
    node = suite[0]
    props = node[0]
    source = CAPTURE_BLOB
    if change == "missing_case":
        suite.remove(node)
    elif change == "duplicate_case":
        suite.append(copy.deepcopy(node))
    elif change == "wrong_source":
        source = "0" * 40
    elif change == "native_failed":
        ET.SubElement(node, "failure")
    elif change == "duplicate_json":
        props[0].set("value", '{"stage":"booking","stage":"booking"}')
    elif change == "missing_stage":
        props.remove(props[0])
    elif change == "wrong_line":
        props[0].set("value", props[0].get("value").replace('"line": 113', '"line": 199'))
    elif change == "unknown_stage":
        props[0].set("value", props[0].get("value").replace('"stage": "booking"', '"stage": "unknown"'))
    ET.ElementTree(suite).write(path)
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    if change == "wrong_sha":
        digest = "0" * 64
    result = verify_junit(path, report_sha256=digest, source_blob=source)
    assert not result["complete"]


def test_raw_junit_positive_and_missing_file(tmp_path):
    import hashlib
    import xml.etree.ElementTree as ET

    from payment_family_reference import CAPTURE_BLOB, verify_junit

    suite, path = _junit(tmp_path)
    ET.ElementTree(suite).write(path)
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    assert verify_junit(path, report_sha256=digest, source_blob=CAPTURE_BLOB)["complete"]
    assert not verify_junit(tmp_path / "missing.xml", report_sha256=digest, source_blob=CAPTURE_BLOB)["complete"]


@pytest.mark.parametrize(
    "change",
    [
        "wrapped_failure",
        "namespaced_failure",
        "wrapped_testcase",
        "duplicate_properties",
        "namespace_spoof",
        "nested_output",
        "namespaced_attribute",
        "nested_property",
    ],
)
def test_noncanonical_junit_tree_rejects(tmp_path, change):
    import hashlib
    import xml.etree.ElementTree as ET

    from payment_family_reference import CAPTURE_BLOB, verify_junit

    suite, path = _junit(tmp_path)
    case = suite[0]
    if change == "wrapped_failure":
        ET.SubElement(ET.SubElement(case, "result"), "failure")
    elif change == "namespaced_failure":
        ET.SubElement(case, "{urn:spoof}failure")
    elif change == "wrapped_testcase":
        suite.remove(case)
        ET.SubElement(suite, "wrapper").append(case)
    elif change == "duplicate_properties":
        props = ET.SubElement(case, "properties")
        prop = case[0][-1]
        case[0].remove(prop)
        props.append(prop)
    elif change == "namespace_spoof":
        ET.SubElement(case, "{urn:spoof}properties")
    elif change == "nested_output":
        ET.SubElement(ET.SubElement(case, "system-out"), "failure")
    elif change == "namespaced_attribute":
        case.set("{urn:spoof}status", "failed")
    elif change == "nested_property":
        ET.SubElement(case[0][0], "failure")
    ET.ElementTree(suite).write(path)
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    assert not verify_junit(path, report_sha256=digest, source_blob=CAPTURE_BLOB)["complete"]


def test_standard_junit_output_leaf_tags_are_supported(tmp_path):
    import hashlib
    import xml.etree.ElementTree as ET

    from payment_family_reference import CAPTURE_BLOB, verify_junit

    suite, path = _junit(tmp_path)
    root = ET.Element("testsuites", {"name": "pytest tests"})
    root.append(suite)
    ET.SubElement(suite, "system-out").text = "opaque native output"
    ET.SubElement(suite[0], "system-err").text = "opaque native stderr"
    ET.ElementTree(root).write(path)
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    assert verify_junit(path, report_sha256=digest, source_blob=CAPTURE_BLOB)["complete"]
