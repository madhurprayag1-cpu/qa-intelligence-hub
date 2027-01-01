"""Inactive, review-only reference; never a release authorization or semantic registry.

Explicit prior-main thresholds, not imported from candidate quality_gate.
Raw synthetic runner observations can conform to this family, but full assertion
coverage and protected artifact provenance remain separate obligations.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import xml.etree.ElementTree as ET
from pathlib import Path

PRIOR_REVISION = "89d22bf491f51a2b15e92af2b82f955d87295c4f"
PRIOR_BLOBS = {
    "qa-engine/quality_gate.py": "8955434a6083af75437f508927f68f79e61a8fd1",
    "tests/unit/test_gate_mutation_kills.py": "601253114438f45e4d74d8184663798d32fb5c5a",
    "QUALITY_GATE.md": "71ec5f7f6a44c526d0606c8eca9f0b3c4564f144",
    "docs/GOVERNANCE.md": "4ca5d27b1b622fa9fa6b10cdd4dfc2c12dbb3dd9",
}
SOURCE = "tests/unit/test_gate_mutation_kills.py"
CLASS = "tests.unit.test_gate_mutation_kills"
PROPERTY = "qa_gate_threshold_observation_v1"
EVENT = "gate_threshold_observation"
# Mapping from the reviewed instrumented candidate source, not the prior policy.
# A changed source blob requires a fresh independent mapping review before use.
CAPTURE_SOURCE_BLOB = "fc070920885eef1e2ead1a5f81982321a61e5dca"
CAPTURE_CALLSITES = {
    "boundary": {"stage": 152, "observation": 157, "assertions": (158, 159, 160, 161, 162)},
    "beyond": {"stage": 165, "observation": 173, "assertions": (174, 175, 176)},
    "cli": {"stage": 670, "observation": 691, "assertions": (688, 692), "first_call_failure": 687},
}
KNOWN_EVENTS = {
    "stage",
    "subtest",
    "assertion_pass",
    "http_status_comparison",
    "synthetic_comparison",
    EVENT,
    "session_finish",
}

POLICIES = {
    "PRODUCTION_STRICT": (100, 0, 0, 0, 85, 80, 85, 90, 70),
    "STAGING_STANDARD": (95, 5, 1, 2, 75, 70, 75, 80, 65),
    "DEV_PR_FAST": (90, 10, 2, 3, 70, 60, 70, 70, 60),
}
# Reviewed candidate-independent branch names + affected input field.
SIGNALS = {
    "pass rate": ("passed_tests", -1),
    "failure rate": ("failed_tests", 1),
    "critical defects": ("critical_defects", 1),
    "contract failures": ("contract_failures", 1),
    "security findings": ("security_vulnerabilities", 1),
    "critical security": ("critical_security_vulnerabilities", 1),
    "pci": ("pci_dss_violations", 1),
    "compliance": ("security_compliance_rate", -0.01),
    "flaky": ("flaky_tests", 1),
    "traceability": ("untested_high_risk_requirements_count", 1),
    "mutation": ("mutation_score", -0.01),
    "groundedness": ("rag_groundedness_score", -0.01),
    "relevance": ("rag_context_relevance_score", -0.01),
    "citations": ("rag_citation_accuracy_score", -0.01),
    "refusal": ("rag_truthful_refusal_score", -0.01),
}
RAG = {
    "--rag-score": ("min_rag_groundedness", 4),
    "--rag-relevance": ("min_rag_context_relevance", 5),
    "--rag-citations": ("min_rag_citation_accuracy", 6),
    "--rag-refusal": ("min_rag_truthful_refusal", 7),
}
PREFIXES = {
    "pass rate": "Pass rate ",
    "failure rate": "Failure rate ",
    "critical defects": "Found 1 critical defects",
    "contract failures": "API contract failures",
    "security findings": "security findings, maximum",
    "critical security": "critical security findings",
    "pci": "PCI DSS cardholder data violations",
    "compliance": "Security compliance rate",
    "flaky": "flaky tests, threshold",
    "traceability": "high-risk requirements without executed passing tests",
    "mutation": "Mutation score ",
    "groundedness": "RAG groundedness score ",
    "relevance": "RAG context relevance score ",
    "citations": "RAG citation accuracy score ",
    "refusal": "RAG truthful refusal score ",
}


def reference_cases():
    cases = {}
    for policy in POLICIES:
        cases[f"test_every_signal_exactly_at_threshold_passes[{policy}]"] = (policy, "boundary", None)
        for signal in SIGNALS:
            cases[f"test_each_signal_just_beyond_threshold_blocks[{signal}-{policy}]"] = (policy, "beyond", signal)
        for flag, (attr, _) in RAG.items():
            cases[f"test_cli_rag_flag_boundary_per_policy[{policy}-{flag}-{attr}]"] = (policy, "cli", flag)
    return cases


def input_at_threshold(policy):
    passed, _, contracts, flakes, grounding, context, citations, refusal, mutation = POLICIES[policy]
    return {
        "total_tests": 100,
        "passed_tests": passed,
        "failed_tests": 100 - passed,
        "skipped_tests": 0,
        "critical_defects": 0,
        "contract_failures": contracts,
        "security_vulnerabilities": 0,
        "critical_security_vulnerabilities": 0,
        "pci_dss_violations": 0,
        "security_compliance_rate": 1.0,
        "flaky_tests": flakes,
        "untested_high_risk_requirements_count": 0,
        "mutation_score": mutation / 100,
        "rag_groundedness_score": grounding / 100,
        "rag_context_relevance_score": context / 100,
        "rag_citation_accuracy_score": citations / 100,
        "rag_truthful_refusal_score": refusal / 100,
    }


def same(a, b):
    if type(a) is not type(b):
        return False
    if type(a) is float:
        return math.isfinite(a) and abs(a - b) <= 1e-12
    if type(a) is dict:
        return a.keys() == b.keys() and all(same(a[k], b[k]) for k in a)
    if type(a) is list:
        return len(a) == len(b) and all(same(x, y) for x, y in zip(a, b))
    return a == b


def expected_matches(name, observation):
    """Validate a complete family observation against explicit prior expectations."""
    cases = reference_cases()
    if name not in cases or type(observation) is not dict:
        return False
    policy, kind, target = cases[name]
    if set(observation) != {"schema_version", "fixture", "case", "policy", "source", "calls"}:
        return False
    source = observation["source"]
    if (
        not same(observation["schema_version"], 1)
        or observation["fixture"] != "synthetic_gate_threshold"
        or observation["case"] != name
        or observation["policy"] != policy
        or type(source) is not dict
        or source.keys() != {"path", "line"}
        or source["path"] != SOURCE
        or type(source["line"]) is not int
        or source["line"] != CAPTURE_CALLSITES[kind]["observation"]
        or type(observation["calls"]) is not list
    ):
        return False
    calls = observation["calls"]
    if kind == "cli":
        _, index = RAG[target]
        floor = POLICIES[policy][index] / 100
        base = ["--policy", policy, "--total", "10", "--passed", "10", "--failed", "0"]
        return same(
            calls,
            [
                {"args": [*base, target, str(floor)], "exit": 0},
                {"args": [*base, target, str(round(floor - 0.01, 2))], "exit": 1},
            ],
        )
    if len(calls) != 1 or type(calls[0]) is not dict or calls[0].keys() != {"input", "result"}:
        return False
    inp = input_at_threshold(policy)
    if kind == "beyond":
        key, delta = SIGNALS[target]
        inp[key] += delta
        if target == "pass rate":
            inp["skipped_tests"] += 1
    result = calls[0]["result"]
    if (
        not same(calls[0]["input"], inp)
        or type(result) is not dict
        or result.keys() != {"passed", "status", "policy", "pass_rate", "failure_rate", "violations"}
    ):
        return False
    expected_pass = kind == "boundary"
    if not (
        same(result["passed"], expected_pass)
        and result["status"] == ("PASSED" if expected_pass else "FAILED")
        and result["policy"] == policy
        and same(result["pass_rate"], inp["passed_tests"] / 100)
        and same(result["failure_rate"], inp["failed_tests"] / 100)
    ):
        return False
    violations = result["violations"]
    # The original beyond test checks a single violation and substring. Preserve
    # those obligations and independently compare the prior policy category.
    return (
        same(violations, [])
        if expected_pass
        else (
            type(violations) is list
            and len(violations) == 1
            and type(violations[0]) is str
            and len(violations[0]) <= 200
            and PREFIXES[target] in violations[0]
        )
    )


def _strict_json(text):
    def unique(pairs):
        result = {}
        for key, val in pairs:
            if key in result:
                raise ValueError("duplicate key")
            result[key] = val
        return result

    def invalid(_):
        raise ValueError("invalid constant")

    return json.loads(text, object_pairs_hook=unique, parse_constant=invalid)


def _opaque(value):
    return (
        type(value) is dict
        and value.keys() == {"bytes", "opaque_hmac_sha256"}
        and type(value["bytes"]) is int
        and value["bytes"] >= 0
        and isinstance(value["opaque_hmac_sha256"], str)
        and re.fullmatch(r"[0-9a-f]{64}", value["opaque_hmac_sha256"]) is not None
    )


def _stage_valid(row, case_name, node, stage_line, assertion_count):
    # Native writer emits expected_failure only as bool True for expected
    # failures and failure details only on failure. Neither is valid in PASS.
    keys = {
        "schema_version",
        "sequence",
        "event",
        "nodeid",
        "junit_identity",
        "stage",
        "outcome",
        "duration_seconds",
        "source",
        "assertion_pass_events_since_previous_stage",
        "captured",
    }
    if row.keys() != keys or row["event"] != "stage" or row["nodeid"] != node:
        return False
    duration = row["duration_seconds"]
    captured = row["captured"]
    return (
        row["outcome"] == "passed"
        and same(row["junit_identity"], [CLASS, case_name])
        and same(row["source"], {"path": SOURCE, "line": stage_line})
        and type(duration) in (float, int)
        and math.isfinite(duration)
        and duration >= 0
        and same(row["assertion_pass_events_since_previous_stage"], assertion_count)
        and type(captured) is dict
        and captured.keys() == {"stdout", "stderr", "log"}
        and all(_opaque(v) for v in captured.values())
    )


def _native_case_valid(native, name, node, kind):
    mapping = CAPTURE_CALLSITES[kind]
    # Exact case has no native subtest / extra typed comparison events.
    if any(row.get("event") not in {"stage", "assertion_pass", EVENT} for row in native):
        return False
    stages = [row for row in native if row.get("event") == "stage"]
    assertions = [row for row in native if row.get("event") == "assertion_pass"]
    observations = [row for row in native if row.get("event") == EVENT]
    if [r.get("stage") for r in stages] != ["setup", "call", "teardown"] or len(observations) != 1:
        return False
    if not all(
        _stage_valid(row, name, node, mapping["stage"], len(mapping["assertions"]) if i == 1 else 0)
        for i, row in enumerate(stages)
    ):
        return False
    if [r.get("assertion_line") for r in assertions] != list(mapping["assertions"]):
        return False
    keys = {
        "schema_version",
        "sequence",
        "event",
        "nodeid",
        "source",
        "assertion_line",
        "expression",
        "evaluated_explanation",
    }
    if any(
        row.keys() != keys
        or type(row["assertion_line"]) is not int
        or not same(row["source"], {"path": SOURCE, "line": row["assertion_line"]})
        or not _opaque(row["expression"])
        or not _opaque(row["evaluated_explanation"])
        for row in assertions
    ):
        return False
    start, call, end = (r["sequence"] for r in stages)
    observed = observations[0]["sequence"]
    if not start < observed < call < end or any(not start < r["sequence"] < call for r in assertions):
        return False
    # CLI success records its two calls between the original two assertions;
    # a first-call failure uses the distinct 687 source and cannot conform.
    if kind == "cli":
        return assertions[0]["sequence"] < observed < assertions[1]["sequence"]
    return all(observed < row["sequence"] for row in assertions)


def evaluate_raw_family(junit: Path, events: Path):
    """Review-only raw artifact comparison.

    The protected caller still must independently authenticate exact candidate
    source blob/revision, native runner version, run ID, attempt, and raw artifact
    digests. Local checkout bytes and matching JSONL/JUnit are not provenance.
    """
    expected = reference_cases()
    conformant = []
    blocked = {}
    try:
        xml, raw = junit.read_bytes(), events.read_bytes()
        source_bytes = (Path(__file__).resolve().parent.parent / SOURCE).read_bytes()
        source_blob = hashlib.sha1(b"blob " + str(len(source_bytes)).encode() + b"\0" + source_bytes).hexdigest()
        if source_blob != CAPTURE_SOURCE_BLOB:
            raise ValueError("unreviewed capture source")
        if b"<!DOCTYPE" in xml.upper() or b"<!ENTITY" in xml.upper():
            raise ValueError("unsafe XML")
        root = ET.fromstring(xml)
        rows = [_strict_json(line) for line in raw.splitlines() if line]
        if not rows or any(type(row) is not dict for row in rows):
            raise ValueError("invalid native event stream")
        if any(type(row.get("sequence")) is not int or not same(row.get("schema_version"), 1) for row in rows) or [
            row["sequence"] for row in rows
        ] != list(range(1, len(rows) + 1)):
            raise ValueError("native event sequence gap")
        if any(type(row.get("event")) is not str or row["event"] not in KNOWN_EVENTS for row in rows):
            raise ValueError("unknown native runner event")
        if (
            sum(row["event"] == "session_finish" for row in rows) != 1
            or rows[-1].get("event") != "session_finish"
            or rows[-1].keys() != {"schema_version", "sequence", "event", "exitstatus", "stage_reports"}
            or not same(rows[-1].get("exitstatus"), 0)
        ):
            raise ValueError("native runner did not finish successfully")
        if not same(rows[-1].get("stage_reports"), sum(r.get("event") in {"stage", "subtest"} for r in rows)):
            raise ValueError("native stage count mismatch")
        family_prefixes = (
            "test_every_signal_exactly_at_threshold_passes",
            "test_each_signal_just_beyond_threshold_blocks",
            "test_cli_rag_flag_boundary_per_policy",
        )
        expected_nodes = {SOURCE + "::" + name for name in expected}
        if any(
            r.get("event") == EVENT
            and (
                r.get("nodeid") not in expected_nodes
                or r.keys() != {"schema_version", "sequence", "event", "nodeid", "observation"}
            )
            for r in rows
        ):
            raise ValueError("unexpected family observation")
        by_name = {}
        for case in root.iter("testcase"):
            if case.get("classname") == CLASS:
                name = case.get("name", "")
                if name.startswith(family_prefixes) and name not in expected:
                    raise ValueError("unexpected family case")
                if name in expected:
                    by_name.setdefault(name, []).append(case)
        for name in expected:
            node = SOURCE + "::" + name
            cases = by_name.get(name, [])
            native = [r for r in rows if r.get("nodeid") == node]
            obs = [r for r in native if r.get("event") == EVENT]
            if len(cases) != 1 or any(cases[0].find(tag) is not None for tag in ("failure", "error", "skipped")):
                blocked[name] = "missing, duplicate or failed JUnit case"
                continue
            vals = [p.get("value") for p in cases[0].findall("properties/property") if p.get("name") == PROPERTY]
            if (
                len(vals) != 1
                or not isinstance(vals[0], str)
                or len(vals[0]) > 8192
                or len(obs) != 1
                or not _native_case_valid(native, name, node, expected[name][1])
            ):
                blocked[name] = "missing or inconsistent native execution/observation"
                continue
            try:
                value = _strict_json(vals[0])
            except (ValueError, TypeError):
                blocked[name] = "invalid observation"
                continue
            if not same(value, obs[0].get("observation")) or not expected_matches(name, value):
                blocked[name] = "independent prior-reference mismatch"
            else:
                conformant.append(name)
    except (ValueError, TypeError, KeyError, OSError, OverflowError, ET.ParseError):
        return {"conformant": [], "blocked": {"artifact": "invalid or failed native artifact"}, "complete": False}
    return {
        "conformant": sorted(conformant),
        "blocked": blocked,
        "complete": len(conformant) == len(expected) and not blocked,
        "junit_sha256": hashlib.sha256(xml).hexdigest(),
        "events_sha256": hashlib.sha256(raw).hexdigest(),
        "review_only": True,
    }
