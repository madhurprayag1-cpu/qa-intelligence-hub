"""The quality-gate API and the CLI/CI gate give the same verdict for the same inputs (roadmap P2-3).

Each case is run through qa-engine/cli_gate.py (exit code + violations in its
PR report) and through POST /quality-gate/evaluate with the equivalent payload.
"""

import dataclasses
import re

import pytest
from fastapi.testclient import TestClient

from app.routers.quality_gate import EvaluateQualityGateRequest, QualityPolicySchema
from cli_gate import run_cli
from quality_gate import PRESET_POLICIES, QualityGateInput, QualityGatePolicy, evaluate_policy_gate
from tests.conftest import authenticated

JUNIT_XML = """<?xml version="1.0" encoding="utf-8"?>
<testsuites><testsuite name="pytest" tests="20" failures="1" errors="0" skipped="2"/></testsuites>
"""

# (case id, policy, CLI args, API signals)
CASES = [
    (
        "clean-strict",
        "PRODUCTION_STRICT",
        ["--total", "40", "--passed", "40", "--failed", "0", "--rag-score", "0.95"],
        {"total_tests": 40, "passed_tests": 40, "failed_tests": 0, "rag_groundedness_score": 0.95},
    ),
    (
        "failures-strict",
        "PRODUCTION_STRICT",
        ["--total", "40", "--passed", "38", "--failed", "2", "--critical-defects", "1", "--contract-failures", "1"],
        {"total_tests": 40, "passed_tests": 38, "failed_tests": 2, "critical_defects": 1, "contract_failures": 1},
    ),
    (
        "tolerated-on-staging",
        "STAGING_STANDARD",
        ["--total", "100", "--passed", "96", "--failed", "4", "--contract-failures", "1"],
        {"total_tests": 100, "passed_tests": 96, "failed_tests": 4, "contract_failures": 1},
    ),
    (
        "rag-below-dev-floor",
        "DEV_PR_FAST",
        [
            "--total",
            "10",
            "--passed",
            "10",
            "--failed",
            "0",
            "--rag-groundedness",
            "0.65",
            "--rag-relevance",
            "0.9",
            "--rag-citations",
            "0.5",
            "--rag-refusal",
            "0.75",
        ],
        {
            "total_tests": 10,
            "passed_tests": 10,
            "failed_tests": 0,
            "rag_groundedness_score": 0.65,
            "rag_context_relevance_score": 0.9,
            "rag_citation_accuracy_score": 0.5,
            "rag_truthful_refusal_score": 0.75,
        },
    ),
    (
        "security-findings",
        "DEV_PR_FAST",
        [
            "--total",
            "10",
            "--passed",
            "10",
            "--failed",
            "0",
            "--security-findings",
            "2",
            "--critical-security",
            "1",
            "--pci-violations",
            "1",
        ],
        {
            "total_tests": 10,
            "passed_tests": 10,
            "failed_tests": 0,
            "security_vulnerabilities": 2,
            "critical_security_vulnerabilities": 1,
            "pci_dss_violations": 1,
        },
    ),
    (
        "empty-suite",
        "PRODUCTION_STRICT",
        ["--total", "0", "--passed", "0", "--failed", "0"],
        {"total_tests": 0, "passed_tests": 0, "failed_tests": 0},
    ),
    (
        "junit-report",
        "STAGING_STANDARD",
        ["--junit-xml", "{junit}"],
        {"total_tests": 20, "passed_tests": 17, "failed_tests": 1, "skipped_tests": 2},
    ),
]


@pytest.fixture(autouse=True)
def _qa_staff_session(client):
    """These routes need a QA staff bearer token off Vercel (roadmap P1-6)."""
    with authenticated(client, "qa@qahub.io"):
        yield


def _cli_verdict(policy, args, tmp_path):
    junit = tmp_path / "junit.xml"
    junit.write_text(JUNIT_XML, encoding="utf-8")
    report = tmp_path / "gate.md"
    argv = ["--policy", policy, "--output-markdown", str(report)]
    argv += [str(junit) if a == "{junit}" else a for a in args]
    exit_code = run_cli(argv)
    violations = re.findall(r"^- ❌ (.+)$", report.read_text(encoding="utf-8"), flags=re.M)
    return exit_code == 0, violations


@pytest.mark.parametrize("case_id,policy,cli_args,api_signals", CASES, ids=[c[0] for c in CASES])
def test_api_and_cli_gate_agree(client: TestClient, tmp_path, case_id, policy, cli_args, api_signals):
    cli_passed, cli_violations = _cli_verdict(policy, cli_args, tmp_path)

    res = client.post("/quality-gate/evaluate", json={"policy_name": policy, **api_signals})
    assert res.status_code == 200, res.text
    api = res.json()

    assert api["passed"] is cli_passed, case_id
    assert api["violations"] == cli_violations, case_id
    assert api["policy_name"] == policy


def test_cases_cover_both_verdicts_and_every_policy():
    verdicts = set()
    for _, policy, _, signals in CASES:
        verdicts.add(evaluate_policy_gate(QualityGateInput(**signals), PRESET_POLICIES[policy]).passed)
    assert verdicts == {True, False}
    assert {c[1] for c in CASES} == set(PRESET_POLICIES)


def test_api_models_are_subsets_of_the_engine_dataclasses():
    """Every API policy/signal field feeds the same-named engine field, with the same default."""
    policy_defaults = {f.name: f.default for f in dataclasses.fields(QualityGatePolicy)}
    for name, field in QualityPolicySchema.model_fields.items():
        assert name in policy_defaults, name
        assert field.default == policy_defaults[name], name

    input_fields = {f.name for f in dataclasses.fields(QualityGateInput)}
    signals = set(EvaluateQualityGateRequest.model_fields) - {"policy_name", "custom_policy"}
    assert signals <= input_fields, signals - input_fields


def test_policies_endpoint_matches_engine_presets(client: TestClient):
    policies = client.get("/quality-gate/policies").json()
    assert set(policies) == set(PRESET_POLICIES)
    for key, preset in PRESET_POLICIES.items():
        for name, value in policies[key].items():
            assert value == getattr(preset, name), (key, name)


def test_custom_policy_matching_a_preset_gives_the_preset_verdict(client: TestClient):
    strict = PRESET_POLICIES["PRODUCTION_STRICT"]
    custom = {name: getattr(strict, name) for name in QualityPolicySchema.model_fields}
    signals = {"total_tests": 40, "passed_tests": 39, "failed_tests": 1, "rag_groundedness_score": 0.8}

    by_name = client.post("/quality-gate/evaluate", json={"policy_name": "PRODUCTION_STRICT", **signals}).json()
    by_values = client.post("/quality-gate/evaluate", json={"custom_policy": custom, **signals}).json()

    assert by_values["passed"] is by_name["passed"] is False
    assert by_values["violations"] == by_name["violations"]
