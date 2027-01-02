"""Create-only development reservation: one winner, no replay, fail closed."""

import subprocess
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import timedelta

import pytest

from delivery.development_reservation import (
    _token,
    LEASE,
    LocalGitRefBackend,
    RefReservationStore,
    ReservationError,
)
from test_external_consumer_native import NativeFixture, prepare
from test_external_consumer_preflight import NOW


@pytest.fixture()
def store(tmp_path):
    repo = str(tmp_path)
    subprocess.run(["git", "init", "-q", repo], check=True)
    subprocess.run(
        [
            "git",
            "-C",
            repo,
            "-c",
            "user.name=t",
            "-c",
            "user.email=t@example.invalid",
            "commit",
            "-q",
            "--allow-empty",
            "-m",
            "base",
        ],
        check=True,
    )
    return RefReservationStore(LocalGitRefBackend(repo))


@pytest.fixture()
def request_():
    return prepare(NativeFixture()).request


def test_reserve_then_claim_once(store, request_):
    res = store.reserve(request_, NOW)
    store.claim(res, NOW + timedelta(seconds=1))
    with pytest.raises(ReservationError, match="Already claimed"):
        store.claim(res, NOW + timedelta(seconds=2))


def test_duplicate_and_replay_reserve_refused(store, request_):
    store.reserve(request_, NOW)
    with pytest.raises(ReservationError, match="replay or duplicate"):
        store.reserve(request_, NOW)
    other_packet = replace(request_, packet_digest="b" * 64)
    with pytest.raises(ReservationError):
        store.reserve(other_packet, NOW)


def test_expired_lease_cannot_claim(store, request_):
    res = store.reserve(request_, NOW)
    with pytest.raises(ReservationError, match="expired"):
        store.claim(res, NOW + LEASE)


def test_forged_token_cannot_claim(store, request_):
    res = store.reserve(request_, NOW)
    with pytest.raises(ReservationError, match="token"):
        store.claim(replace(res, lease_token="0" * 64), NOW)


def test_claim_without_reservation_refused(store, request_):
    res = store.reserve(request_, NOW)
    other = RefReservationStore(store._b.__class__(str(store._b._dir) + "-missing"))
    with pytest.raises(ReservationError, match="No reservation"):
        other.claim(res, NOW)


def test_revoke_blocks_claim_and_later_reserve(store, request_):
    res = store.reserve(request_, NOW)
    store.revoke(request_, NOW)
    with pytest.raises(ReservationError, match="revoked"):
        store.claim(res, NOW)
    with pytest.raises(ReservationError):
        store.reserve(request_, NOW)


def test_revoke_before_reserve_persists(store, request_):
    store.revoke(request_, NOW)
    with pytest.raises(ReservationError):
        store.reserve(request_, NOW)


def test_ambiguous_blocks_retry_and_reconcile_fails_closed(store, request_):
    res = store.reserve(request_, NOW)
    store.claim(res, NOW)
    store.mark_ambiguous(res, NOW)
    with pytest.raises(ReservationError):
        store.reserve(request_, NOW)
    with pytest.raises(ReservationError, match="ambiguous"):
        store.reconcile(res, NOW)


def test_concurrent_reservations_have_exactly_one_winner(store, request_):
    def attempt(_):
        try:
            store.reserve(request_, NOW)
            return True
        except ReservationError:
            return False

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(attempt, range(8)))
    assert results.count(True) == 1


def test_different_issues_do_not_block_each_other(store, request_):
    store.reserve(request_, NOW)
    store.reserve(replace(request_, issue_id=request_.issue_id + 1), NOW)


def test_altered_scope_cannot_claim(store, request_):
    res = store.reserve(request_, NOW)
    forged_request = replace(request_, base_sha="c" * 40, approved_paths=("frontend/src/x.tsx",))
    forged = replace(
        res,
        request=forged_request,
        lease_token=__import__("delivery.development_reservation", fromlist=["x"])._token(
            forged_request, res.expires_at
        ),
    )
    with pytest.raises(ReservationError, match="does not match"):
        store.claim(forged, NOW)


def test_altered_expiry_cannot_claim(store, request_):
    res = store.reserve(request_, NOW)
    later = res.expires_at + timedelta(days=1)
    forged = replace(res, expires_at=later, lease_token=_token(request_, later))
    with pytest.raises(ReservationError, match="does not match"):
        store.claim(forged, NOW)


def test_ambiguous_before_claim_blocks_claim(store, request_):
    res = store.reserve(request_, NOW)
    store.mark_ambiguous(res, NOW)
    with pytest.raises(ReservationError, match="Ambiguous"):
        store.claim(res, NOW)


def test_revoke_between_check_and_claim_leaves_no_usable_claim(store, request_):
    res = store.reserve(request_, NOW)
    real_create = store._b.create

    def revoke_then_create(ref, payload=""):
        if "/claimed/" in ref:
            store.revoke(request_, NOW)
        return real_create(ref, payload)

    store._b.create = revoke_then_create
    with pytest.raises(ReservationError, match="revoked"):
        store.claim(res, NOW)


def test_storage_failure_propagates_not_silently_accepted(store, request_):
    res = store.reserve(request_, NOW)

    def broken(ref, payload=""):
        raise ReservationError("Ref storage failure; nothing persisted")

    store._b.create = broken
    with pytest.raises(ReservationError, match="storage failure"):
        store.revoke(request_, NOW)
    with pytest.raises(ReservationError, match="storage failure"):
        store.mark_ambiguous(res, NOW)
