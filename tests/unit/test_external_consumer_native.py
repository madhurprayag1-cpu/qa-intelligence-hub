from copy import deepcopy
from dataclasses import replace

import pytest

from autonomous.owner_receipts import OWNER_ID, OWNER_LOGIN, REPOSITORY_ID
from delivery.external_consumer_native import prepare_development
from delivery.github_app import REPOSITORY
from test_external_consumer_preflight import BASE, NOW, fixture

ROOT = f"repos/{REPOSITORY}"
RUN = f"{ROOT}/actions/runs/10"
ISSUE = f"{ROOT}/issues/123"
MAIN = f"{ROOT}/git/ref/heads/main"
JOBS = f"{RUN}/attempts/1/jobs?per_page=100&page=1"
ARTIFACTS = f"{RUN}/artifacts?per_page=100&page=1"
BRANCHES = f"{ROOT}/branches?per_page=100&page=1"


class NativeFixture:
    def __init__(self):
        source = fixture()
        owner = {"id": OWNER_ID, "login": OWNER_LOGIN, "type": "User"}
        source["run"]["actor"] = owner
        source["run"]["triggering_actor"] = owner
        source["issue"]["user"] = owner
        source["issue"]["performed_via_github_app"] = None
        self.responses = {
            ROOT: {
                "id": REPOSITORY_ID,
                "full_name": REPOSITORY,
                "owner": owner,
                "default_branch": "main",
                "archived": False,
            },
            RUN: source["run"],
            ISSUE: source["issue"],
            MAIN: {"ref": "refs/heads/main", "object": {"type": "commit", "sha": BASE}},
            JOBS: {"total_count": 1, "jobs": source["jobs"]},
            ARTIFACTS: {"total_count": 1, "artifacts": source["artifacts"]},
            BRANCHES: [{"name": "main"}],
        }
        self.archive = source["archive_bytes"]
        self.reads = []

    def get(self, endpoint, *, max_bytes):
        assert 0 < max_bytes <= 8_000_000
        self.reads.append(endpoint)
        return deepcopy(self.responses[endpoint])

    def download_archive(self, artifact_id, *, max_bytes):
        assert artifact_id == 30 and max_bytes == 128_000
        self.reads.append("archive")
        return self.archive


def prepare(native, **kwargs):
    return prepare_development(
        native=native,
        run_id=10,
        issue_number=123,
        trusted_base=BASE,
        now=NOW,
        **kwargs,
    )


def test_fresh_native_records_create_only_development_reservation_request():
    native = NativeFixture()
    result = prepare(native)
    assert result.blocker == "protected_development_claim_unconfigured"
    assert result.request is not None
    assert result.request.operation == "development"
    assert result.request.repository_id == REPOSITORY_ID
    assert result.request.owner_id == OWNER_ID
    assert result.request.run_id == 10
    assert result.request.artifact_id == 30
    assert result.request.issue_id == 456
    assert result.request.base_sha == BASE
    assert result.request.packet_digest
    assert result.request.task_branches
    assert not result.ready_for_execution and not result.publication_authorized and not result.release_authorized
    assert native.reads.count(MAIN) == 2
    assert native.reads.count(ISSUE) == 2
    assert native.reads.count(RUN) == 2


@pytest.mark.parametrize(
    "target,field,value",
    [
        (ROOT, "archived", True),
        (ROOT, "owner", {"login": OWNER_LOGIN, "id": 999, "type": "User"}),
        (RUN, "id", 999),
        (RUN, "actor", {"login": OWNER_LOGIN, "id": OWNER_ID, "type": "Bot"}),
        (ISSUE, "performed_via_github_app", {"id": 99}),
        (ISSUE, "id", False),
        (MAIN, "object", {"type": "commit", "sha": "b" * 40}),
        (JOBS, "total_count", 2),
        (ARTIFACTS, "total_count", 2),
    ],
)
def test_invalid_native_authority_never_creates_request(target, field, value):
    native = NativeFixture()
    native.responses[target][field] = value
    result = prepare(native)
    assert result.blocker == "native_development_evidence_unverified"
    assert result.request is None and not result.ready_for_execution


def test_transport_failure_does_not_leak_raw_exception():
    native = NativeFixture()

    def failed(endpoint, *, max_bytes):
        raise RuntimeError("private credential")

    native.get = failed
    result = prepare(native)
    assert result.blocker == "native_development_evidence_unverified"
    assert result.request is None
    assert "private" not in repr(result)


def test_race_between_initial_and_final_reads_blocks_request():
    native = NativeFixture()
    original = native.get

    def racing(endpoint, *, max_bytes):
        item = original(endpoint, max_bytes=max_bytes)
        if endpoint == MAIN and native.reads.count(MAIN) == 2:
            item["object"]["sha"] = "b" * 40
        return item

    native.get = racing
    assert prepare(native).request is None


def test_observed_branch_blocks_development_reservation():
    native = NativeFixture()
    initial = prepare(native)
    native.responses[BRANCHES] = [{"name": "main"}, {"name": initial.request.task_branches[0]}]
    result = prepare(native)
    assert result.request is None
    assert result.blocker == "branch_collision_reconcile"


def test_branch_pagination_must_have_no_duplicate_names():
    native = NativeFixture()
    native.responses[BRANCHES] = [{"name": "same"}, {"name": "same"}]
    assert prepare(native).request is None


def test_claim_request_binds_exact_validated_scope_not_just_branches():
    result = prepare(NativeFixture())
    assert len(result.request.requirement_digest) == 64
    assert result.request.approved_paths == ("frontend/src/AirlineView.tsx",)
    assert result.request.dispatch_created_at.isoformat() == "2026-12-31T12:00:00+00:00"
    assert result.request.verified_at == NOW


@pytest.mark.parametrize("target", [RUN, ISSUE, JOBS, ARTIFACTS, ROOT])
def test_change_in_any_native_provenance_recheck_blocks(target):
    native = NativeFixture()
    original = native.get

    def racing(endpoint, *, max_bytes):
        item = original(endpoint, max_bytes=max_bytes)
        if endpoint == target and native.reads.count(endpoint) == 2:
            item["changed"] = True
        return item

    native.get = racing
    assert prepare(native).request is None


def test_branch_on_second_complete_inventory_blocks():
    native = NativeFixture()
    branch = prepare(native).request.task_branches[0]
    native.reads.clear()
    original = native.get

    def racing(endpoint, *, max_bytes):
        result = original(endpoint, max_bytes=max_bytes)
        if endpoint == BRANCHES and native.reads.count(endpoint) == 2:
            result.append({"name": branch})
        return result

    native.get = racing
    assert prepare(native).request is None


def test_branch_inventory_uses_next_page_and_detects_collision():
    native = NativeFixture()
    initial = prepare(native)
    native.responses[BRANCHES] = [{"name": "main"}] + [{"name": f"branch-{i}"} for i in range(99)]
    native.responses[f"{ROOT}/branches?per_page=100&page=2"] = [{"name": initial.request.task_branches[0]}]
    result = prepare(native)
    assert result.blocker == "branch_collision_reconcile"
    assert result.request is None


def test_unterminated_branch_inventory_cannot_authorize_request():
    native = NativeFixture()
    for page in range(1, 21):
        native.responses[f"{ROOT}/branches?per_page=100&page={page}"] = [
            {"name": f"branch-{page}-{i}"} for i in range(100)
        ]
    assert prepare(native).request is None


def test_oversize_native_artifact_is_never_downloaded():
    native = NativeFixture()
    native.responses[ARTIFACTS]["artifacts"][0]["size_in_bytes"] = 128001
    assert prepare(native).request is None
    assert "archive" not in native.reads


@pytest.mark.parametrize("field", ["ready_for_execution", "publication_authorized", "release_authorized"])
def test_preparation_authority_flags_cannot_be_initialized_true(field):
    result = prepare(NativeFixture())
    # dataclasses.replace rejects init=False with ValueError in Python 3.12
    # and TypeError in 3.13. Require the exact field-specific rejection.
    with pytest.raises(
        (TypeError, ValueError),
        match=rf"^field {field} is declared with init=False, it cannot be specified with replace\(\)$",
    ):
        replace(result, **{field: True})
    assert result.ready_for_execution is False
    assert result.publication_authorized is False
    assert result.release_authorized is False


def test_development_request_operation_cannot_be_overridden():
    request = prepare(NativeFixture()).request
    with pytest.raises(
        (TypeError, ValueError),
        match=r"^field operation is declared with init=False, it cannot be specified with replace\(\)$",
    ):
        replace(request, operation="merge")
    assert request.operation == "development"


def test_branch_inventory_missing_known_main_is_inconsistent():
    native = NativeFixture()
    native.responses[BRANCHES] = []
    assert prepare(native).request is None
