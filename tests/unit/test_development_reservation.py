"""Create-only development reservation: one winner, no replay, fail closed."""

import subprocess
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import timedelta

import pytest

from delivery.development_reservation import (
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
