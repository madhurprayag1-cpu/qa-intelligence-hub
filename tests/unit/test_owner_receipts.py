"""Native owner receipt tests use synthetic API responses, never real comments."""

from copy import deepcopy
from datetime import datetime, timezone
import json

import pytest

from autonomous.owner_receipts import (
    Enrollment,
    Pin,
    ReceiptBlocked,
    ReceiptRevoked,
    OWNER_LOGIN,
    OWNER_ID,
    REPOSITORY_ID,
    REPOSITORY,
    REVOKE_PREFIX,
    SCOPE_PREFIX,
    live_verify,
    owner_requirement_digest,
    reverify_for_effect,
)

BASE = "a" * 40
POLICY = "b" * 40
NOW = datetime(2027, 1, 1, 12, tzinfo=timezone.utc)
SCOPE = ("docs/INTERVIEW_DEMO.md",)
ENROLL = Enrollment(REPOSITORY_ID, OWNER_ID, POLICY)
ROOT = f"repos/{REPOSITORY}"
ISSUE = f"{ROOT}/issues/10"
OWNER = {"id": ENROLL.owner_id, "login": OWNER_LOGIN, "type": "User"}


def fixture():
    repo = {
        "id": REPOSITORY_ID,
        "owner": OWNER.copy(),
        "full_name": REPOSITORY,
        "default_branch": "main",
        "archived": False,
    }
    issue = {
        "id": 11,
        "number": 10,
        "state": "open",
        "author_association": "OWNER",
        "user": OWNER.copy(),
        "performed_via_github_app": None,
        "repository_url": f"https://api.github.com/{ROOT}",
        "title": "Portfolio doc",
        "body": "### Problem statement\nFind the demo\n### Proposed behavior\nClarify the intro\n"
        "### Testable acceptance criteria\n- Intro accurately describes the demo\n"
        "### Risks and dependencies\nNone",
        "comments": 1,
        "updated_at": "2027-01-01T11:00:00Z",
    }
    record = {
        "repository": REPOSITORY,
        "repository_id": REPOSITORY_ID,
        "owner_id": OWNER_ID,
        "issue_number": 10,
        "issue_id": 11,
        "requirement_digest": owner_requirement_digest(issue, ENROLL, 10),
        "base_sha": BASE,
        "allowed_paths": list(SCOPE),
        "operations": ["modified"],
        "purpose": "merge",
        "risk": "low",
        "policy_sha": POLICY,
        "expires_at": "2027-01-02T11:00:00Z",
        "max_attempts": 2,
        "max_runtime_seconds": 1200,
        "max_spend_usd_cents": 0,
        "free_only": True,
    }
    comment = {
        "id": 300,
        "user": OWNER.copy(),
        "author_association": "OWNER",
        "performed_via_github_app": None,
        "issue_url": f"https://api.github.com/{ISSUE}",
        "created_at": "2027-01-01T11:00:00Z",
        "updated_at": "2027-01-01T11:00:00Z",
        "body": SCOPE_PREFIX + json.dumps(record),
    }
    return repo, issue, [comment]


class Native:
    def __init__(self, data=None):
        self.repo, self.issue, self.comments = data or fixture()
        self.late_issue = None
        self.late_comment = None
        self.issue_reads = 0

    def __call__(self, endpoint):
        if endpoint == ROOT:
            return deepcopy(self.repo)
        if endpoint == ISSUE:
            self.issue_reads += 1
            return deepcopy(self.late_issue if self.issue_reads > 1 and self.late_issue is not None else self.issue)
        if endpoint == f"{ISSUE}/comments?per_page=100&page=1":
            return deepcopy(self.comments)
        if endpoint == f"{ROOT}/issues/comments/300":
            return deepcopy(self.late_comment if self.late_comment is not None else self.comments[0])
        raise AssertionError(endpoint)


def params(native=None, **kwargs):
    return dict(
        enrollment=ENROLL,
        issue_number=10,
        purpose="merge",
        expected_base_sha=BASE,
        expected_paths=SCOPE,
        now=NOW,
        pinned=None,
        revoked_ids=frozenset(),
        get=native or Native(),
        **kwargs,
    )


def verify(native=None, **kwargs):
    args = params(native)
    args.update(kwargs)
    return live_verify(**args)


def effect(native=None, **kwargs):
    args = params(native)
    args.update(pinned=verify().pin, attempts_used=0, elapsed_runtime_seconds=0, spent_usd_cents=0)
    args.update(kwargs)
    return reverify_for_effect(**args)


def edit_scope(native, **fields):
    record = json.loads(native.comments[0]["body"][len(SCOPE_PREFIX) :])
    record.update(fields)
    native.comments[0]["body"] = SCOPE_PREFIX + json.dumps(record)


def test_owner_exact_native_receipt_enroll_then_reverify():
    receipt = verify()
    assert receipt.scope.allowed_paths == SCOPE and receipt.pin.comment_id == 300
    assert not receipt.pinned_for_effect
    observed = effect()
    assert observed.pinned_for_effect and observed.pin == receipt.pin


@pytest.mark.parametrize(
    "field,value",
    [
        ("id", 201),
        ("login", "imposter"),
        ("type", "Bot"),
    ],
)
def test_counterfeit_owner_author_cannot_authorize(field, value):
    native = Native()
    native.comments[0]["user"][field] = value
    with pytest.raises(ReceiptBlocked):
        verify(native)


def test_counterfeit_issue_author_and_repository_transfer_block():
    native = Native()
    native.issue["user"]["id"] = 201
    with pytest.raises(ReceiptBlocked):
        verify(native)
    native = Native()
    native.repo["owner"]["id"] = 201
    with pytest.raises(ReceiptBlocked):
        verify(native)


@pytest.mark.parametrize(
    "field,value",
    [
        ("author_association", "MEMBER"),
        ("performed_via_github_app", {"id": 1}),
        ("issue_url", "https://api.github.com/repos/other/repo/issues/10"),
        ("updated_at", "2027-01-01T11:01:00Z"),
        ("created_at", None),
    ],
)
def test_comment_metadata_must_be_exact_unedited_owner_comment(field, value):
    native = Native()
    native.comments[0][field] = value
    with pytest.raises(ReceiptBlocked):
        verify(native)


@pytest.mark.parametrize(
    "field,value",
    [
        ("purpose", "release"),
        ("owner_id", 999),
        ("repository_id", 999),
        ("issue_number", 11),
        ("issue_id", 12),
        ("requirement_digest", "f" * 64),
        ("base_sha", "c" * 40),
        ("policy_sha", "c" * 40),
        ("risk", "medium"),
        ("allowed_paths", ["AGENTS.md"]),
        ("operations", ["modified", "deleted"]),
        ("max_attempts", 4),
        ("max_attempts", True),
        ("max_runtime_seconds", 7201),
        ("max_runtime_seconds", 0),
        ("free_only", False),
        ("max_spend_usd_cents", 1),
        ("max_spend_usd_cents", False),
        ("expires_at", "2027-01-01T12:00:00Z"),
        ("expires_at", "2027-01-09T12:00:00Z"),
    ],
)
def test_wrong_scope_budget_or_expiry_blocks(field, value):
    native = Native()
    edit_scope(native, **{field: value})
    with pytest.raises(ReceiptBlocked):
        verify(native)


def test_edited_requirement_digest_blocks_even_if_issue_still_open():
    native = Native()
    native.issue["body"] = native.issue["body"].replace("Clarify the intro", "Do another thing")
    with pytest.raises(ReceiptBlocked, match="requirement"):
        verify(native)


def test_duplicate_receipts_and_comment_count_or_missing_metadata_block():
    native = Native()
    native.comments.append(dict(native.comments[0], id=301))
    native.issue["comments"] = 2
    with pytest.raises(ReceiptBlocked, match="duplicate owner scope"):
        verify(native)
    native = Native()
    native.comments.clear()
    with pytest.raises(ReceiptBlocked, match="count changed"):
        verify(native)
    native = Native()
    native.issue.pop("comments")
    with pytest.raises(ReceiptBlocked, match="metadata"):
        verify(native)


def test_issue_scope_receipts_are_purpose_specific():
    native = Native()
    merge_comment = deepcopy(native.comments[0])
    edit_scope(native, purpose="release")
    native.comments[0]["id"] = 301
    native.comments.insert(0, merge_comment)
    native.issue["comments"] = 2
    assert verify(native).purpose == "merge"


def test_owner_marker_revokes_and_tombstone_survives_marker_deletion():
    native = Native()
    receipt = verify()
    marker = dict(
        native.comments[0],
        id=301,
        body=REVOKE_PREFIX
        + json.dumps(
            {
                "receipt_comment_id": 300,
                "receipt_sha256": receipt.pin.body_digest,
            }
        ),
    )
    native.comments.append(marker)
    native.issue["comments"] = 2
    with pytest.raises(ReceiptRevoked) as revoked:
        effect(native)
    assert revoked.value.comment_id == 300
    with pytest.raises(ReceiptRevoked):
        effect(revoked_ids=frozenset({300}))


def test_nonowner_marker_is_not_authority():
    native = Native()
    marker = dict(
        native.comments[0],
        id=301,
        user={"id": 999, "login": "stranger", "type": "User"},
        body=REVOKE_PREFIX + json.dumps({"receipt_comment_id": 300, "receipt_sha256": "0" * 64}),
    )
    native.comments.append(marker)
    native.issue["comments"] = 2
    assert effect(native).pin.comment_id == 300


def test_scope_edit_in_same_second_is_caught_by_protected_pin():
    native = Native()
    edit_scope(native, max_attempts=1)
    with pytest.raises(ReceiptBlocked, match="Pinned"):
        effect(native)


def test_scope_and_issue_drift_during_read_block():
    native = Native()
    native.late_comment = dict(native.comments[0], body="changed")
    with pytest.raises(ReceiptBlocked, match="changed or disappeared"):
        effect(native)
    native = Native()
    native.late_issue = dict(native.issue, updated_at="2027-01-01T11:01:00Z")
    with pytest.raises(ReceiptBlocked, match="Issue changed"):
        effect(native)


@pytest.mark.parametrize(
    "kwargs",
    [
        {"pinned": None},
        {"pinned": Pin(301, "1" * 64, NOW)},
        {"attempts_used": 2},
        {"elapsed_runtime_seconds": 1200},
        {"spent_usd_cents": 1},
        {"revoked_ids": None},
    ],
)
def test_effect_requires_pin_and_available_protected_counters(kwargs):
    with pytest.raises(ReceiptBlocked):
        effect(**kwargs)
