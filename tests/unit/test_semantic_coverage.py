"""Independent oracle contract must fail when candidate/runtime evidence lies."""

import copy
import hashlib
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "qa-engine"))
from semantic_coverage import audit_required_coverage  # noqa: E402

BASE = "a" * 40
REV = "b" * 40
TEST_ID = "pytest::test_demo::test_expected_count"


def fixture():
    return (
        {
            "schema_version": 1,
            "trusted_revision": BASE,
            "cases": [
                {
                    "stable_test_id": TEST_ID,
                    "assertions": [
                        {"comparison": "typed_equality", "path": "tests/test_demo.py", "line": 10, "expected": 12}
                    ],
                }
            ],
        },
        [
            {
                "stable_test_id": TEST_ID,
                "commit_sha": REV,
                "status": "PASS",
                "evidence_report_sha256": "1" * 64,
                "evidence_events_sha256": "2" * 64,
                "semantic_proof_status": "partial",
                "proof_items": [
                    {"kind": "assertion", "path": "tests/test_demo.py", "line": 10, "expected": "12", "actual": "12"}
                ],
            }
        ],
    )


def audit(registry, cases, base=BASE, revision=REV):
    # Test harness simulates a separately authenticated registry digest.
    digest = hashlib.sha256(json.dumps(registry, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    return audit_required_coverage(
        registry=registry,
        cases=cases,
        verified_native_revision=revision,
        trusted_registry_revision=base,
        trusted_registry_sha256=digest,
    )


def test_independent_expected_outcome_verified():
    r = audit(*fixture())
    assert r.complete and r.fully_verified_cases == r.required_cases == 1
    registry, cases = fixture()
    result = audit_required_coverage(
        registry=registry,
        cases=cases,
        verified_native_revision=REV,
        trusted_registry_revision=BASE,
        trusted_registry_sha256="0" * 64,
    )
    assert not result.complete


@pytest.mark.parametrize(
    "mutation",
    [
        "false_pass",
        "changed_oracle",
        "missing_compare",
        "wrong_source",
        "duplicate_capture",
        "extra_capture",
        "missing_case_contract",
        "unexecuted_contract",
        "duplicate_case",
        "wrong_digest",
        "evidence_gap",
        "wrong_revision",
        "same_base_candidate",
        "wrong_type",
        "unverified_native_status",
    ],
)
def test_independent_contract_rejects_incomplete_or_wrong_proof(mutation):
    registry, cases = fixture()
    row = cases[0]
    item = row["proof_items"][0]
    if mutation == "false_pass":
        item["actual"] = "13"
    elif mutation == "changed_oracle":
        item["expected"] = item["actual"] = "13"
    elif mutation == "missing_compare":
        row["proof_items"] = []
    elif mutation == "wrong_source":
        item["line"] = 11
    elif mutation == "duplicate_capture":
        row["proof_items"].append(copy.deepcopy(item))
    elif mutation == "extra_capture":
        row["proof_items"].append({**item, "line": 20})
    elif mutation == "missing_case_contract":
        registry["cases"] = []
    elif mutation == "unexecuted_contract":
        registry["cases"].append({**registry["cases"][0], "stable_test_id": "missing-test"})
    elif mutation == "duplicate_case":
        cases.append(copy.deepcopy(row))
    elif mutation == "wrong_digest":
        row["evidence_report_sha256"] = "unknown"
    elif mutation == "evidence_gap":
        row["evidence_gap"] = True
    elif mutation == "wrong_revision":
        row["commit_sha"] = "c" * 40
    elif mutation == "same_base_candidate":
        assert not audit(registry, cases, base=REV, revision=REV).complete
        return
    elif mutation == "wrong_type":
        item["expected"] = item["actual"] = "true"
    elif mutation == "unverified_native_status":
        row["status"] = "FAIL"
    # A naked producer claim of verified must never unlock.
    row["semantic_proof_status"] = "verified"
    assert not audit(registry, cases).complete
