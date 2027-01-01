"""Negative controls for the local, non-activating unattended-policy evaluator."""

from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

from autonomous.unattended_policy import (
    Change,
    Evidence,
    OwnerScope,
    REPOSITORY,
    eligibility_blockers,
)

BASE, HEAD, POLICY = "a" * 40, "b" * 40, "c" * 40
NOW = datetime(2027, 1, 1, tzinfo=timezone.utc)
SCOPE = OwnerScope(
    REPOSITORY, 123, "REQ-001", ("docs/INTERVIEW_DEMO.md",), POLICY, NOW - timedelta(hours=1), NOW + timedelta(hours=1)
)
EVIDENCE = Evidence(
    REPOSITORY, 123, "REQ-001", BASE, HEAD, POLICY, 456, 789, True, True, True, True, True, True, True, True, True
)
CHANGES = (Change("docs/INTERVIEW_DEMO.md", "modified"),)


def evaluate(scope=SCOPE, evidence=EVIDENCE, changes=CHANGES, **kwargs):
    return eligibility_blockers(
        scope,
        evidence,
        changes,
        now=NOW,
        active=kwargs.pop("active", True),
        revoked=kwargs.pop("revoked", False),
        **kwargs,
    )


def test_narrow_owner_scope_eligible():
    assert evaluate() == []


@pytest.mark.parametrize(
    "scope",
    [
        replace(SCOPE, repository="other/repo"),
        replace(SCOPE, owner_id=999),
        replace(SCOPE, requirement_id=""),
        replace(SCOPE, expires_at=NOW),
        replace(SCOPE, issued_at=NOW + timedelta(seconds=1)),
        replace(SCOPE, policy_sha="d" * 40),
        replace(SCOPE, allowed_paths=()),
    ],
)
def test_scope_mismatch_or_invalid_is_blocked(scope):
    assert evaluate(scope=scope)


@pytest.mark.parametrize(
    "evidence",
    [
        replace(EVIDENCE, repository="other/repo"),
        replace(EVIDENCE, owner_id=999),
        replace(EVIDENCE, requirement_id="REQ-999"),
        replace(EVIDENCE, independent_reviewer_id=456),
        replace(EVIDENCE, independent_reviewer_id=0),
        replace(EVIDENCE, trusted_owner_receipt=False),
        replace(EVIDENCE, native_protections_pass=False),
        replace(EVIDENCE, exact_revision_ci_pass=False),
        replace(EVIDENCE, complete_test_evidence=False),
        replace(EVIDENCE, required_semantic_proof_verified=False),
        replace(EVIDENCE, required_semantic_proof_verified=None),
        replace(EVIDENCE, zero_required_flakes=False),
        replace(EVIDENCE, resolved_review_threads=False),
        replace(EVIDENCE, independent_risk_review=False),
        replace(EVIDENCE, current_base_head_verified=False),
        replace(EVIDENCE, base_sha="a"),
        replace(EVIDENCE, head_sha="b"),
        replace(EVIDENCE, base_sha=HEAD),
    ],
)
def test_bad_or_incomplete_observations_block(evidence):
    assert evaluate(evidence=evidence)


@pytest.mark.parametrize(
    "path",
    [
        "AGENTS.md",
        "docs/GOVERNANCE.md",
        ".github/workflows/release-production.yml",
        "backend/app/core/auth.py",
        "backend/migrations/new.py",
        "frontend/src/qa/payments.ts",
        "../docs/INTERVIEW_DEMO.md",
        "docs//INTERVIEW_DEMO.md",
        r"docs\INTERVIEW_DEMO.md",
        "docs/INTERVIEW_DEMO.md\x00",
    ],
)
def test_outside_static_allowlist_blocked_even_when_owner_scope_claims_it(path):
    assert evaluate(scope=replace(SCOPE, allowed_paths=(path,)), changes=(Change(path, "modified"),))


@pytest.mark.parametrize("status", ["renamed", "removed", "copied", "added", None])
def test_only_modified_known_paths_allowed(status):
    assert evaluate(changes=(Change(CHANGES[0].path, status),))


def test_empty_duplicate_or_extra_changes_block():
    assert evaluate(changes=())
    assert evaluate(changes=CHANGES * 2)
    assert evaluate(changes=(*CHANGES, Change("README.md", "modified")))


def test_not_activated_or_revoked_blocks():
    assert evaluate(active=False)
    assert evaluate(revoked=True)
    assert evaluate(active="true")


def test_dedicated_read_only_css_requires_proven_color_only_change():
    from autonomous.unattended_policy import PRESENTATION_PATH, cosmetic_css_only

    old = ".not-found-view {\n  color: var(--text-primary);\n}\n"
    new = old.replace("--text-primary", "--text-secondary")
    assert cosmetic_css_only(old, new)
    for proposed in [
        old.replace("color:", "opacity:"),
        old.replace("var(--text-primary)", "url(https://example.test)"),
        old.replace(".not-found-view", "body"),
        old + "body { display: none; }\n",
        old.replace("color:", "color: transparent; color:"),
    ]:
        assert not cosmetic_css_only(old, proposed)
    scope = replace(SCOPE, allowed_paths=(PRESENTATION_PATH,))
    assert evaluate(scope=scope, changes=(Change(PRESENTATION_PATH, "modified"),))
    assert evaluate(scope=scope, changes=(Change(PRESENTATION_PATH, "modified", True),)) == []


def test_coalesced_serving_to_candidate_diff_catches_earlier_critical_change(tmp_path):
    import subprocess
    from autonomous.unattended_policy import classify_revision_changes

    def git(*args):
        result = subprocess.run(["git", "-C", str(tmp_path), *args], check=True, capture_output=True, text=True)
        return result.stdout.strip()

    git("init", "-q")
    git("config", "user.email", "qa@example.invalid")
    git("config", "user.name", "Synthetic Test")
    doc = tmp_path / "README.md"
    critical = tmp_path / "AGENTS.md"
    doc.write_text("initial")
    critical.write_text("protected")
    git("add", ".")
    git("commit", "-qm", "initial")
    serving = git("rev-parse", "HEAD")
    critical.write_text("modified critical policy")
    git("add", "AGENTS.md")
    git("commit", "-qm", "critical earlier")
    intermediate = git("rev-parse", "HEAD")
    doc.write_text("routine latest")
    git("add", "README.md")
    git("commit", "-qm", "routine latest")
    candidate = git("rev-parse", "HEAD")
    scope = replace(SCOPE, allowed_paths=("README.md",))
    assert evaluate(scope=scope, changes=classify_revision_changes(tmp_path, intermediate, candidate)) == []
    assert evaluate(scope=scope, changes=classify_revision_changes(tmp_path, serving, candidate))
    with pytest.raises(ValueError):
        classify_revision_changes(tmp_path, candidate, serving)
