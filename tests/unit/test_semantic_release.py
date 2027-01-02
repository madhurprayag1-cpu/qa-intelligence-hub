"""The protected release proof gate rejects missing, stale and fabricated evidence."""

import base64
import copy
from collections import Counter
import gzip
import json
from pathlib import Path

import pytest

from scripts import check_semantic_release as gate

SHA = "a" * 40
RUN, ATTEMPT = 42, 2
RUN_NAME = "RUN-CI-42-AAAAAAAA-A2"


def encode(snapshot):
    raw = json.dumps(snapshot).encode()
    sidecar = base64.b64encode(gzip.compress(raw))
    manifest = {key: value for key, value in snapshot.items() if key != "records"}
    manifest.update(
        records_file=f".qa/evidence/{RUN_NAME}.json.gz.b64",
        records_encoding="gzip+base64",
        records_sha256=gate.digest(sidecar),
        records_decoded_sha256=gate.digest(raw),
    )
    return manifest, sidecar


def fixture():
    records = []
    proof = {}
    source = {
        "provider": "GitHub Actions",
        "workflow_run_id": RUN,
        "run_attempt": ATTEMPT,
        "workflow_run_url": f"https://github.com/{gate.REPO}/actions/runs/{RUN}",
        "tested_revision": SHA,
        "runner_report_cases": 3,
        "runner_event_cases": 3,
        "semantic_proof_complete": True,
        "semantic_proof_verified_cases": 3,
        "flaky_playwright_cases": 0,
    }
    for index, (agent, (field, *_rest)) in enumerate(gate.RUNNERS.items()):
        test_id = f"case-{index}"
        operand = {
            "kind": "assertion",
            "comparison": "typed_equality",
            "passed": True,
            "expected": "12",
            "actual": "12",
            "path": "tests/test_foo.py",
            "line": 10,
        }
        records.append(
            {
                "test_id": test_id,
                "stable_test_id": test_id,
                "agent": agent,
                "commit_sha": SHA,
                "status": "PASS",
                "semantic_proof_status": "verified",
                "evidence_report_sha256": "1" * 64,
                "evidence_events_sha256": "2" * 64,
                "proof_items": [operand],
            }
        )
        proof[agent] = {
            "report_sha256": "1" * 64,
            "events_sha256": "2" * 64,
            "passed": 1,
            # Synthetic test control only; current Vitest and Playwright
            # producer never establishes this independently verified coverage.
            "semantic_cases": {
                test_id: {
                    "test_id": test_id,
                    "comparisons": Counter({("typed_equality", "12", "12", "tests/test_foo.py", 10): 1}),
                }
            },
        }
        source[field] = 1
    return {
        "run_id": RUN_NAME,
        "commit_sha": SHA,
        "source": source,
        "records": records,
        "total_tests": 3,
        "passed_tests": 3,
        "failed_tests": 0,
        "skipped_tests": 0,
    }, proof


def validate(snapshot, proof):
    manifest, sidecar = encode(snapshot)
    records = gate.validate_snapshot(manifest, sidecar, SHA, RUN, ATTEMPT, proof)
    registry = {
        "schema_version": 1,
        "cases": [
            {
                "stable_test_id": f"case-{index}",
                "assertions": [
                    {"comparison": "typed_equality", "path": "tests/test_foo.py", "line": 10, "expected": 12}
                ],
            }
            for index in range(3)
        ],
    }
    canonical = gate.digest(json.dumps(registry, sort_keys=True, separators=(",", ":"), allow_nan=False).encode())
    gate.verify_registry(records, registry, "c" * 40, canonical, SHA)


def test_complete_synthetic_control():
    validate(*fixture())


@pytest.mark.parametrize("key", ["records_sha256", "records_decoded_sha256"])
def test_missing_or_wrong_digests_block(key):
    snapshot, proof = fixture()
    manifest, sidecar = encode(snapshot)
    for value in [None, "0" * 64]:
        broken = dict(manifest, **{key: value})
        with pytest.raises(gate.Blocked, match="digest"):
            gate.validate_snapshot(broken, sidecar, SHA, RUN, ATTEMPT, proof)


def test_wrong_attempt_or_manifest_counts_block():
    snapshot, proof = fixture()
    manifest, sidecar = encode(snapshot)
    with pytest.raises(gate.Blocked):
        gate.validate_snapshot(manifest, sidecar, SHA, RUN, 3, proof)
    snapshot["source"]["run_attempt"] = 1
    with pytest.raises(gate.Blocked, match="provenance"):
        validate(snapshot, proof)
    snapshot, proof = fixture()
    manifest, sidecar = encode(snapshot)
    manifest["passed_tests"] = 0
    with pytest.raises(gate.Blocked, match="disagrees"):
        gate.validate_snapshot(manifest, sidecar, SHA, RUN, ATTEMPT, proof)


@pytest.mark.parametrize(
    "field,value",
    [
        ("status", "FAIL"),
        ("status", "SKIPPED"),
        ("semantic_proof_status", "partial"),
        ("semantic_proof_status", "unverified"),
        ("evidence_report_sha256", "0" * 64),
        ("evidence_events_sha256", "0" * 64),
        ("commit_sha", "b" * 40),
        ("proof_items", []),
    ],
)
def test_incomplete_case_blocks_even_with_green_summary(field, value):
    snapshot, proof = fixture()
    snapshot["records"][0][field] = value
    with pytest.raises(gate.Blocked):
        validate(snapshot, proof)


def test_bare_verified_or_fabricated_comparison_blocks():
    snapshot, proof = fixture()
    proof["GitHubActions-Vitest"]["semantic_cases"] = {}
    with pytest.raises(gate.Blocked, match="missing or mismatched"):
        validate(snapshot, proof)
    snapshot, proof = fixture()
    snapshot["records"][0]["proof_items"][0]["expected"] = "13"
    with pytest.raises(gate.Blocked, match="missing or mismatched"):
        validate(snapshot, proof)


def test_duplicate_or_removed_case_counts_block():
    snapshot, proof = fixture()
    snapshot["records"][1]["test_id"] = snapshot["records"][0]["test_id"]
    with pytest.raises(gate.Blocked, match="duplicate"):
        validate(snapshot, proof)
    snapshot, proof = fixture()
    snapshot["records"].pop()
    with pytest.raises(gate.Blocked, match="count"):
        validate(snapshot, proof)


def test_exact_raw_native_comparison_source_and_types():
    comparisons = [
        {"event": "stage", "junit_identity": ["tests.Example", "test_a"], "nodeid": "node"},
        {
            "event": "synthetic_comparison",
            "comparison": "typed_equality",
            "passed": True,
            "nodeid": "node",
            "expected": 12,
            "actual": 12,
            "source": {"path": "tests/test_foo.py", "line": 10},
        },
    ]
    raw = "\n".join(json.dumps(event) for event in comparisons).encode()
    records = gate.captured_pytest_comparisons(raw)
    assert records == {
        "pytest::tests.Example::test_a": Counter({("typed_equality", "12", "12", "tests/test_foo.py", 10): 1})
    }
    status_events = copy.deepcopy(comparisons)
    status_events[1].update(
        event="http_status_comparison", comparison="native_http_status_equality", expected=200, actual=200
    )
    assert gate.captured_pytest_comparisons("\n".join(json.dumps(event) for event in status_events).encode()) == {
        "pytest::tests.Example::test_a": Counter(
            {("native_http_status_equality", "200", "200", "tests/test_foo.py", 10): 1}
        )
    }
    status_events[1].update(expected=12, actual=12)
    with pytest.raises(gate.Blocked, match="HTTP status"):
        gate.captured_pytest_comparisons("\n".join(json.dumps(event) for event in status_events).encode())
    for mutation in [
        {"actual": 12.0},
        {"actual": 11},
        {"source": {"path": "../spoof", "line": 10}},
        {"nodeid": "another"},
        {"passed": False},
    ]:
        broken = copy.deepcopy(comparisons)
        broken[1].update(mutation)
        with pytest.raises(gate.Blocked):
            gate.captured_pytest_comparisons("\n".join(json.dumps(event) for event in broken).encode())


def test_gate_threshold_observation_events_are_accepted_but_never_count_as_proof():
    stage = {"event": "stage", "junit_identity": ["tests.Example", "test_a"], "nodeid": "node"}
    observation = {"event": "gate_threshold_observation", "nodeid": "node", "observation": {"calls": []}}
    raw = "\n".join(json.dumps(row) for row in (stage, observation)).encode()
    assert gate.captured_pytest_comparisons(raw) == {}
    for broken in (
        {"event": "gate_threshold_observation", "nodeid": "node"},
        {"event": "gate_threshold_observation", "nodeid": 1, "observation": {}},
        {"event": "gate_threshold_observation", "nodeid": "node", "observation": []},
        {"event": "unknown_event", "nodeid": "node"},
    ):
        with pytest.raises(gate.Blocked, match="Malformed native Pytest event"):
            gate.captured_pytest_comparisons("\n".join(json.dumps(row) for row in (stage, broken)).encode())


def test_public_identity_matches_the_snapshot_redaction_exactly():
    import hashlib

    safe = "pytest::tests.security.test_authz_matrix::test_authz_matrix[edge|GET /x/{id}|anonymous]"
    assert gate.public_identity(safe) == safe
    unsafe = "pytest::tests.Example::test_a[https://example.test/a]"
    expected = "pytest::redacted-id-" + hashlib.sha256(unsafe.encode()).hexdigest()[:32]
    assert gate.public_identity(unsafe) == expected
    secret_like = "vitest::src/x.test.ts::token=abc"
    assert (
        gate.public_identity(secret_like)
        == "vitest::redacted-id-" + hashlib.sha256(secret_like.encode()).hexdigest()[:32]
    )
    long_run = "pytest::tests.Example::test_" + "A" * 60
    assert gate.public_identity(long_run).startswith("pytest::redacted-id-")

    # The gate's copy must never drift from the producer's rule (export_test_history.safe_id).
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "qa-engine"))
    import export_test_history

    for raw in (safe, unsafe, secret_like, long_run, "pytest::a::b c", "pytest::a::b\n", "pytest::a::caf\u00e9"):
        assert (gate.public_identity(raw) == raw) == export_test_history.safe_id(raw)


def test_native_artifact_digest_is_mandatory(monkeypatch):
    raw = b"some immutable ZIP bytes"
    entry = {
        "name": "proof",
        "id": 3,
        "expired": False,
        "size_in_bytes": len(raw),
        "workflow_run": {"id": RUN, "head_sha": SHA},
        "digest": "sha256:" + gate.digest(raw),
    }
    monkeypatch.setattr(gate, "gh_json", lambda _url: {"total_count": 1, "artifacts": [entry]})
    monkeypatch.setattr(gate, "gh_raw", lambda _url: raw)
    assert gate.artifact(RUN, SHA, "proof") == raw
    entry["digest"] = "sha256:" + "0" * 64
    with pytest.raises(gate.Blocked, match="digest mismatch"):
        gate.artifact(RUN, SHA, "proof")
    entry.pop("digest")
    with pytest.raises(gate.Blocked, match="No authoritative"):
        gate.artifact(RUN, SHA, "proof")

    manifest = {"checks": {"checkpoint": {"workflow_run_id": RUN, "check_run_id": 20}}}
    metadata = {
        "id": RUN,
        "run_attempt": ATTEMPT,
        "path": ".github/workflows/ci.yml",
        "head_sha": SHA,
        "head_branch": "main",
        "status": "completed",
        "conclusion": "success",
        "event": "pull_request",
        "repository": {"full_name": gate.REPO},
        "head_repository": {"full_name": gate.REPO},
    }
    monkeypatch.setattr(gate, "gh_json", lambda _url: metadata)
    with pytest.raises(gate.Blocked, match="workflow attempt unavailable"):
        gate.native_attempt(manifest, SHA, ("checkpoint",), "ci.yml")
    metadata["event"] = "push"
    metadata["head_repository"] = {"full_name": "untrusted/fork"}
    with pytest.raises(gate.Blocked, match="workflow attempt unavailable"):
        gate.native_attempt(manifest, SHA, ("checkpoint",), "ci.yml")


def test_workflow_guards_before_migration_and_promotion():
    repo = Path(__file__).resolve().parents[2]
    release = (repo / ".github/workflows/release-production.yml").read_text()
    migrate = (repo / ".github/workflows/migrate-production.yml").read_text()
    assert release.count('git archive "$GITHUB_SHA^" scripts/check_semantic_release.py') == 2
    assert release.index("check_semantic_release.py") < release.index("  migrate:")
    assert release.rindex("check_semantic_release.py") < release.index("vercel_release.py promote")
    assert migrate.index('git archive "$SHA^" scripts/check_semantic_release.py') < migrate.index(
        "Run vercel_migrate.py"
    )
    assert "continue-on-error" not in release
    assert "if: vars.AUTO_RELEASE_ENABLED == 'true'" in release


def test_raw_duplicate_comparisons_cannot_be_hidden_in_snapshot():
    snapshot, proof = fixture()
    native = proof["GitHubActions-Pytest"]["semantic_cases"]["case-0"]["comparisons"]
    native[("typed_equality", "12", "12", "tests/test_foo.py", 10)] = 2
    with pytest.raises(gate.Blocked, match="missing or mismatched"):
        validate(snapshot, proof)


def test_forged_expected_and_actual_matching_raw_still_fail_independent_contract():
    snapshot, proof = fixture()
    snapshot["records"][0]["proof_items"][0].update(expected="99", actual="99")
    proof["GitHubActions-Pytest"]["semantic_cases"]["case-0"]["comparisons"] = Counter(
        {("typed_equality", "99", "99", "tests/test_foo.py", 10): 1}
    )
    with pytest.raises(gate.Blocked, match="Independent contract coverage blocked"):
        validate(snapshot, proof)


def test_producer_partial_label_does_not_defeat_independent_contract_proof():
    snapshot, proof = fixture()
    for record in snapshot["records"]:
        record["semantic_proof_status"] = "partial"
    snapshot["source"]["semantic_proof_complete"] = False
    snapshot["source"]["semantic_proof_verified_cases"] = 0
    validate(snapshot, proof)


def test_native_stable_identity_substitution_blocks_even_when_case_count_matches():
    snapshot, proof = fixture()
    snapshot["records"][0]["stable_test_id"] = "different-case"
    with pytest.raises(gate.Blocked):
        validate(snapshot, proof)


def test_vitest_explicit_comparison_multiset_and_wrong_attempt():
    item = {"expected": 12, "actual": 12, "line": 10, "attemptIndex": 0, "passed": True}
    row = {
        "classname": "src/example.test.ts",
        "name": "synthetic",
        "file": "frontend/src/example.test.ts",
        "syntheticComparisons": [item, item.copy()],
        "comparisonEvidenceGaps": 0,
    }
    raw = json.dumps({"cases": [row]}).encode()
    captured = gate.captured_vitest_comparisons(raw)
    assert captured == {
        "vitest::src/example.test.ts::synthetic": Counter(
            {
                ("typed_equality", "12", "12", "frontend/src/example.test.ts", 10): 2,
            }
        )
    }
    row["syntheticComparisons"][1]["attemptIndex"] = 1
    with pytest.raises(gate.Blocked, match="attempt"):
        gate.captured_vitest_comparisons(json.dumps({"cases": [row]}).encode())


def test_scoped_gate_tolerates_vitest_cases_with_no_capture_fields_but_never_partial_ones():
    bare = {"classname": "src/example.test.ts", "name": "plain", "file": "frontend/src/example.test.ts"}
    raw = json.dumps({"cases": [bare]}).encode()
    with pytest.raises(gate.Blocked, match="comparison evidence gap"):
        gate.captured_vitest_comparisons(raw)
    assert gate.captured_vitest_comparisons(raw, tolerate_uncaptured=True) == {
        "vitest::src/example.test.ts::plain": Counter()
    }
    gapped = {**bare, "comparisonEvidenceGaps": 4, "syntheticComparisons": []}
    with pytest.raises(gate.Blocked, match="comparison evidence gap"):
        gate.captured_vitest_comparisons(json.dumps({"cases": [gapped]}).encode())
    assert gate.captured_vitest_comparisons(json.dumps({"cases": [gapped]}).encode(), True) == {
        "vitest::src/example.test.ts::plain": Counter()
    }
    for partial in ({"comparisonEvidenceGaps": -1}, {"comparisonEvidenceGaps": None}, {"syntheticComparisons": []}):
        with pytest.raises(gate.Blocked):
            gate.captured_vitest_comparisons(json.dumps({"cases": [{**bare, **partial}]}).encode(), True)


def test_playwright_independent_stable_ids_and_matrix_proof():
    report = {
        "suites": [
            {
                "title": "demo.spec.ts",
                "file": "demo.spec.ts",
                "specs": [{"id": "spec", "title": "synthetic", "line": 8, "tests": [{"projectName": "firefox"}]}],
            }
        ]
    }
    identities = gate.playwright_case_identities(json.dumps(report).encode())
    stable = "playwright::demo.spec.ts::[firefox] > synthetic"
    assert identities == {("spec", "firefox"): (stable, "playwright::demo.spec.ts:8::synthetic")}
    comparison = {
        "kind": "synthetic_equality",
        "matcher": "toBe",
        "outcome": "passed",
        "expected": True,
        "actual": True,
        "source": {"file": "tests/ui/demo.spec.ts", "line": 8},
    }
    step = {"category": "test.step", "outcome": "completed", "skipped": False, "synthetic_equality": comparison}
    event = {
        "test_id": "spec",
        "project": "firefox",
        "retry": 0,
        "status": "passed",
        "steps": [step, copy.deepcopy(step)],
    }
    captured = gate.captured_playwright_comparisons(json.dumps({"cases": [event]}).encode(), identities)
    assert captured[stable] == Counter({("typed_equality", "true", "true", "tests/ui/demo.spec.ts", 8): 2})
    evidence = {
        "passed": 1,
        "report_sha256": "1" * 64,
        "events_sha256": "2" * 64,
        "semantic_cases": {stable: {"test_id": identities[("spec", "firefox")][1], "comparisons": captured[stable]}},
    }
    gapped_event = {**event, "steps": [{**step, "synthetic_equality_gap": True}]}
    raw_gapped = json.dumps({"cases": [gapped_event]}).encode()
    with pytest.raises(gate.Blocked, match="comparison evidence gap"):
        gate.captured_playwright_comparisons(raw_gapped, identities)
    assert gate.captured_playwright_comparisons(raw_gapped, identities, True) == {stable: Counter()}
    malformed = json.dumps({"cases": [{**event, "steps": [{**step, "synthetic_equality_gap": "yes"}]}]}).encode()
    with pytest.raises(gate.Blocked, match="comparison evidence gap"):
        gate.captured_playwright_comparisons(malformed, identities, True)
    records = gate.matrix_semantic_records(evidence, SHA, "firefox")
    registry = {
        "schema_version": 1,
        "cases": [
            {
                "stable_test_id": stable,
                "assertions": [
                    {"comparison": "typed_equality", "path": "tests/ui/demo.spec.ts", "line": 8, "expected": True},
                    {"comparison": "typed_equality", "path": "tests/ui/demo.spec.ts", "line": 8, "expected": True},
                ],
            }
        ],
    }
    canonical = gate.digest(json.dumps(registry, sort_keys=True, separators=(",", ":"), allow_nan=False).encode())
    gate.verify_registry(records, registry, "c" * 40, canonical, SHA)
    evidence["semantic_cases"][stable]["comparisons"] = Counter()
    with pytest.raises(gate.Blocked, match="matrix semantic proof"):
        gate.matrix_semantic_records(evidence, SHA, "firefox")
    event["project"] = "webkit"
    with pytest.raises(gate.Blocked, match="Unmatched native"):
        gate.captured_playwright_comparisons(json.dumps({"cases": [event]}).encode(), identities)


def test_registry_must_exist_in_prior_main_archive_and_match_raw_digest(tmp_path, monkeypatch):
    monkeypatch.setattr(gate, "__file__", str(tmp_path / "scripts/check_semantic_release.py"))
    raw = b'{"schema_version":1,"cases":[]}'
    with pytest.raises(gate.Blocked, match="Missing independently reviewed"):
        gate.load_registry(gate.digest(raw), "c" * 40, SHA)
    (tmp_path / ".qa").mkdir()
    (tmp_path / ".qa/semantic_contract_registry.json").write_bytes(raw)
    with pytest.raises(gate.Blocked, match="digest mismatch"):
        gate.load_registry("0" * 64, "c" * 40, SHA)
    with pytest.raises(gate.Blocked, match="prior-main contract revision"):
        gate.load_registry(gate.digest(raw), SHA, SHA)
    registry, canonical = gate.load_registry(gate.digest(raw), "c" * 40, SHA)
    with pytest.raises(gate.Blocked, match="Independent contract coverage blocked"):
        gate.verify_registry(fixture()[0]["records"], registry, "c" * 40, canonical, SHA)


@pytest.mark.parametrize(
    "field,value",
    [
        ("comparison", None),
        ("comparison", "unsupported"),
        ("comparison", "native_http_status_equality"),
        ("passed", None),
        ("passed", False),
        ("passed", 1),
    ],
)
def test_snapshot_comparison_requires_exact_operator_and_outcome(field, value):
    snapshot, proof = fixture()
    item = snapshot["records"][0]["proof_items"][0]
    if value is None:
        item.pop(field)
    else:
        item[field] = value
    assert not gate.comparison_verified(snapshot["records"][0], proof["GitHubActions-Pytest"])


@pytest.mark.parametrize(
    "item",
    [
        {"kind": "coverage_notice", "description": "truncated"},
        None,
        {"kind": "assertion", "comparison": "typed_equality"},
        {"kind": "execution", "comparison": "typed_equality", "passed": True, "expected": "12", "actual": "12"},
    ],
)
def test_snapshot_does_not_hide_malformed_or_truncated_items(item):
    snapshot, proof = fixture()
    snapshot["records"][0]["proof_items"].append(item)
    assert not gate.comparison_verified(snapshot["records"][0], proof["GitHubActions-Pytest"])


def test_http_operator_cannot_be_substituted_even_with_same_scalar_value():
    snapshot, proof = fixture()
    record = snapshot["records"][0]
    native = proof["GitHubActions-Pytest"]
    record["proof_items"][0].update(expected="200", actual="200", comparison="native_http_status_equality")
    comparisons = native["semantic_cases"]["case-0"]
    comparisons["comparisons"] = Counter({("native_http_status_equality", "200", "200", "tests/test_foo.py", 10): 1})
    assert gate.comparison_verified(record, native)
    record["proof_items"][0]["comparison"] = "typed_equality"
    assert not gate.comparison_verified(record, native)


@pytest.mark.parametrize("status", [99, 600, True, 200.0])
def test_native_http_snapshot_token_requires_integer_status_in_range(status):
    snapshot, proof = fixture()
    record = snapshot["records"][0]
    native = proof["GitHubActions-Pytest"]
    record["proof_items"][0].update(
        expected=json.dumps(status), actual=json.dumps(status), comparison="native_http_status_equality"
    )
    native["semantic_cases"]["case-0"]["comparisons"] = Counter(
        {("native_http_status_equality", json.dumps(status), json.dumps(status), "tests/test_foo.py", 10): 1}
    )
    assert not gate.comparison_verified(record, native)


@pytest.mark.parametrize("gap", [None, True, False, 1, -1, 0.0, "0"])
def test_vitest_requires_explicit_integer_zero_evidence_gaps(gap):
    row = {
        "classname": "src/example.test.ts",
        "name": "synthetic",
        "file": "frontend/src/example.test.ts",
        "syntheticComparisons": [{"expected": 12, "actual": 12, "line": 10, "attemptIndex": 0, "passed": True}],
    }
    if gap is not None:
        row["comparisonEvidenceGaps"] = gap
    with pytest.raises(gate.Blocked, match="gap"):
        gate.captured_vitest_comparisons(json.dumps({"cases": [row]}).encode())


@pytest.mark.parametrize("gap", [True, 0, 1, None, "false"])
def test_playwright_rejects_raw_gap_even_with_clean_sibling(gap):
    stable = "playwright::demo.spec.ts::[firefox] > synthetic"
    identities = {("spec", "firefox"): (stable, "playwright::demo.spec.ts:8::synthetic")}
    step = {
        "category": "test.step",
        "outcome": "completed",
        "skipped": False,
        "synthetic_equality": {
            "kind": "synthetic_equality",
            "matcher": "toBe",
            "outcome": "passed",
            "expected": True,
            "actual": True,
            "source": {"file": "tests/ui/demo.spec.ts", "line": 8},
        },
    }
    event = {
        "test_id": "spec",
        "project": "firefox",
        "retry": 0,
        "status": "passed",
        "steps": [step, {"synthetic_equality": None, "synthetic_equality_gap": gap}],
    }
    with pytest.raises(gate.Blocked, match="gap"):
        gate.captured_playwright_comparisons(json.dumps({"cases": [event]}).encode(), identities)


def test_pytest_unavailable_explicit_comparison_cannot_disappear_beside_valid():
    stage = {"event": "stage", "junit_identity": ["tests.Example", "test_a"], "nodeid": "node"}
    valid = {
        "event": "synthetic_comparison",
        "comparison": "typed_equality",
        "passed": True,
        "nodeid": "node",
        "expected": 12,
        "actual": 12,
        "source": {"path": "tests/test_foo.py", "line": 10},
    }
    unavailable = {
        "event": "synthetic_comparison",
        "comparison": "unavailable",
        "nodeid": "node",
        "source": {"path": "tests/test_foo.py", "line": 11},
    }
    with pytest.raises(gate.Blocked):
        gate.captured_pytest_comparisons("\n".join(json.dumps(row) for row in (stage, valid, unavailable)).encode())


@pytest.mark.parametrize("malformed", [None, {}, {"event": []}, {"event": "unavailable"}])
def test_pytest_malformed_event_row_blocks_instead_of_being_ignored(malformed):
    raw = json.dumps(malformed).encode()
    with pytest.raises(gate.Blocked, match="Malformed native Pytest"):
        gate.captured_pytest_comparisons(raw)


def test_vitest_explicit_null_gap_count_is_not_zero():
    row = {
        "classname": "src/example.test.ts",
        "name": "synthetic",
        "file": "frontend/src/example.test.ts",
        "syntheticComparisons": [],
        "comparisonEvidenceGaps": None,
    }
    with pytest.raises(gate.Blocked, match="gap"):
        gate.captured_vitest_comparisons(json.dumps({"cases": [row]}).encode())


def test_execution_observation_is_not_an_independent_comparison():
    snapshot, proof = fixture()
    record, native = snapshot["records"][0], proof["GitHubActions-Pytest"]
    record["proof_items"].append(
        {"kind": "execution", "description": "Runner-recorded HTTP 200; not independently verified."}
    )
    assert gate.comparison_verified(record, native)
    record["proof_items"].pop(0)
    assert not gate.comparison_verified(record, native)


def _without_comparisons(snapshot, proof, index=0):
    """Make one case a plain runner pass with no captured comparison."""
    record = snapshot["records"][index]
    record["proof_items"] = []
    record["semantic_proof_status"] = "unverified"
    proof[record["agent"]]["semantic_cases"][record["stable_test_id"]]["comparisons"] = Counter()
    return record["stable_test_id"]


def test_scoped_registry_lets_an_out_of_scope_case_have_no_comparisons():
    snapshot, proof = fixture()
    stable = _without_comparisons(snapshot, proof)
    snapshot["source"]["semantic_proof_complete"] = False
    snapshot["source"]["semantic_proof_verified_cases"] = 2
    manifest, sidecar = encode(snapshot)
    others = {r["stable_test_id"] for r in snapshot["records"]} - {stable}
    # Schema 1 behaviour (None) and a scope that requires the case both block.
    for required in (None, others | {stable}):
        with pytest.raises(gate.Blocked, match="comparison"):
            gate.validate_snapshot(manifest, sidecar, SHA, RUN, ATTEMPT, proof, required)
    records = gate.validate_snapshot(manifest, sidecar, SHA, RUN, ATTEMPT, proof, others)
    assert len(records) == 3


def test_scoped_registry_still_checks_native_identity_for_out_of_scope_cases():
    snapshot, proof = fixture()
    stable = _without_comparisons(snapshot, proof)
    snapshot["records"][0]["status"] = "FAIL"
    manifest, sidecar = encode(snapshot)
    with pytest.raises(gate.Blocked):
        gate.validate_snapshot(manifest, sidecar, SHA, RUN, ATTEMPT, proof, set())
    snapshot["records"][0]["status"] = "PASS"
    snapshot["records"][0]["evidence_report_sha256"] = "9" * 64
    manifest, sidecar = encode(snapshot)
    with pytest.raises(gate.Blocked, match="native report"):
        gate.validate_snapshot(manifest, sidecar, SHA, RUN, ATTEMPT, proof, {stable})


def test_scoped_required_ids_reads_only_an_exact_int_schema_two():
    cases = [{"stable_test_id": "a"}, {"stable_test_id": "b"}, "junk"]
    assert gate.scoped_required_ids({"schema_version": 1, "cases": cases}) is None
    assert gate.scoped_required_ids({"schema_version": 2, "cases": cases}) == {"a", "b"}
    for bad in (True, 2.0, "2"):
        assert gate.scoped_required_ids({"schema_version": bad, "cases": cases}) is None


def test_matrix_scoped_case_without_comparisons_is_allowed_only_out_of_scope():
    evidence = {
        "passed": 1,
        "report_sha256": "1" * 64,
        "events_sha256": "2" * 64,
        "semantic_cases": {"s": {"test_id": "t", "comparisons": Counter()}},
    }
    assert gate.matrix_semantic_records(evidence, SHA, "firefox", {"other"})[0]["proof_items"] == []
    for required in (None, {"s"}):
        with pytest.raises(gate.Blocked, match="matrix semantic proof"):
            gate.matrix_semantic_records(evidence, SHA, "firefox", required)
