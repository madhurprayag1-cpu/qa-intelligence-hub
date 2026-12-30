"""Cross-component, synthetic acceptance controls for the approved SDLC roadmap.

These tests prove policy behavior in isolation, not live provider, sandbox,
deployment, or production readiness.
"""

from copy import deepcopy
from dataclasses import replace
from hashlib import sha256

import pytest

from autonomous.release_gate import validate_candidate_manifest
from delivery.intake import parse_issue
from delivery.orchestrator import dry_run
from delivery.reviewer import IndependentReviewEvidence, review, review_publish_evidence
from delivery.runner import evaluate_junit
from tests.unit import test_release_candidate_manifest as release_fixtures


@pytest.mark.requirement("REQ-AUTO-INTAKE-001")
def test_owner_requirement_content_drift_changes_immutable_plan_identity():
    repository = "owner/repo"
    base = "a" * 40
    paths = ("tests/unit/test_demo.py",)
    issue = {
        "repository": {"full_name": repository},
        "sender": {"login": "owner"},
        "issue": {
            "number": 17,
            "state": "open",
            "user": {"login": "owner"},
            "body": (
                "### Problem statement\nReport the expected outcome.\n"
                "### Proposed behavior\nDisplay a verified result.\n"
                "### Testable acceptance criteria\n- Shows the verified result.\n"
                "### Risks and dependencies\nNone."
            ),
        },
    }
    args = dict(repository=repository, trusted_owner="owner", base_sha=base, approved_paths=paths)
    accepted = parse_issue(issue, **args)
    plan = dry_run(accepted)
    assert plan["state"]["stage"] == "PLANNED"
    assert not plan["mutation_performed"] and not plan["release_authorized"]
    changed = deepcopy(issue)
    changed["issue"]["body"] = changed["issue"]["body"].replace("verified result", "unverified result")
    assert parse_issue(changed, **args).digest != accepted.digest
    changed["sender"]["login"] = "untrusted"
    with pytest.raises(ValueError):
        parse_issue(changed, **args)


@pytest.mark.requirement("REQ-AUTO-REVIEW-001")
def test_green_focused_test_is_not_independent_acceptance_or_publication_authority():
    base, candidate = "a" * 40, "b" * 40
    approved = ("tests/unit/test_demo.py",)
    issue = {
        "repository": {"full_name": "owner/repo"},
        "sender": {"login": "owner"},
        "issue": {
            "number": 18,
            "state": "open",
            "user": {"login": "owner"},
            "body": (
                "### Problem statement\nA wrong test may pass.\n"
                "### Proposed behavior\nVerify the actual business criterion.\n"
                "### Testable acceptance criteria\n- Exact expected case passes.\n"
                "### Risks and dependencies\nNone."
            ),
        },
    }
    requirement = parse_issue(
        issue, repository="owner/repo", trusted_owner="owner", base_sha=base, approved_paths=approved
    )
    wrong = b'<testsuite tests="1"><testcase classname="trusted" name="irrelevant"/></testsuite>'
    evidence = evaluate_junit(wrong, revision=candidate, run_id="runner-1", exit_code=0)
    advisory = review(
        expected_revision=candidate,
        requirement_digest=requirement.digest,
        changed_paths=approved,
        approved_paths=approved,
        coding_agent="coder",
        reviewing_agent="verifier",
        evidence=evidence,
    )
    assert advisory.passed and not advisory.release_authorized
    record = IndependentReviewEvidence(
        source_id="protected-test-workflow",
        verifier_id="trusted-verifier",
        run_id="runner-1",
        requirement_digest=requirement.digest,
        base_sha=base,
        revision=candidate,
        test_source_sha=base,
        junit=wrong,
        report_digest=sha256(wrong).hexdigest(),
        exit_code=0,
    )
    params = dict(
        requirement=requirement,
        expected_requirement_digest=requirement.digest,
        expected_base_sha=base,
        expected_revision=candidate,
        changed_paths=approved,
        coding_agent="coder",
        trusted_verifier_id="trusted-verifier",
        trusted_source_id="protected-test-workflow",
        trusted_run_id="runner-1",
        trusted_test_source_sha=base,
        expected_coverage={0: (("trusted", "business_case"),)},
    )
    refused = review_publish_evidence(record=record, **params)
    assert not refused.passed and not refused.publication_authorized
    exact = wrong.replace(b"irrelevant", b"business_case")
    valid = review_publish_evidence(
        record=replace(record, junit=exact, report_digest=sha256(exact).hexdigest()), **params
    )
    assert valid.passed
    assert not valid.publication_authorized and not valid.release_authorized


@pytest.mark.requirement("REQ-AUTO-RELEASE-001")
def test_release_producer_and_independent_consumer_reject_a_falsely_green_partial_manifest():
    runs, metadata = release_fixtures.samples()
    manifest = release_fixtures.manifest(runs, metadata)
    args = dict(
        expected_sha=release_fixtures.SHA,
        required_checks=release_fixtures.gate.REQUIRED_CHECKS,
        now=release_fixtures.NOW,
    )
    assert manifest["verdict"] == "GO"
    assert validate_candidate_manifest(manifest, **args) == []
    tampered = deepcopy(manifest)
    del tampered["checks"]["E2E (webkit)"]
    # A GO label cannot replace the absent browser evidence.
    assert tampered["verdict"] == "GO"
    assert validate_candidate_manifest(tampered, **args)
    runs[-1]["conclusion"] = "failure"
    failed = release_fixtures.manifest(runs, metadata)
    assert failed["verdict"] == "NO_GO"
    assert validate_candidate_manifest(failed, **args)


@pytest.mark.requirement("REQ-AUTO-INTAKE-001")
def test_mixed_ownership_blocks_before_proposal_or_execution():
    from delivery.intake import Requirement
    from delivery.orchestrator import ExecutionBudget, execute_candidate

    requirement = Requirement(
        repository="owner/repo",
        issue_number=19,
        base_sha="a" * 40,
        approved_paths=("frontend/src/Example.tsx", "tests/ui/example.spec.ts"),
        problem="Two roles involved",
        proposed_behavior="Split the task before executable work",
        acceptance_criteria=("Each role has separate scope",),
        risks="None",
        digest="c" * 64,
    )

    def must_not_run(*args, **kwargs):
        pytest.fail("No proposal or sandbox call is authorized for mixed roles")

    result = execute_candidate(
        requirement,
        provider=must_not_run,
        sandbox=must_not_run,
        coding_agent="coder",
        reviewing_agent="reviewer",
        budget=ExecutionBudget(),
    )
    assert result["state"]["stage"] == "BLOCKED"
    assert not result["publication_authorized"] and not result["draft_created"]
