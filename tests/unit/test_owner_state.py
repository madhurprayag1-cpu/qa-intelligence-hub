"""Synthetic owner-scope transaction tests; no native API, production state or effects."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

from autonomous.owner_receipts import OWNER_ID, REPOSITORY_ID, Pin, Receipt
from autonomous.owner_state import SQLiteOwnerState, StateBlocked
from autonomous.unattended_policy import REPOSITORY, OwnerScope

NOW = datetime(2027, 1, 1, 12, tzinfo=timezone.utc)
HEAD = "a" * 40
PROOF = "b" * 64


def _receipt(attempts=2, seconds=120):
    scope = OwnerScope(REPOSITORY, OWNER_ID, "GH-7", ("README.md",), "c" * 40, NOW, NOW + timedelta(hours=1))
    return Receipt(
        scope,
        "d" * 64,
        7,
        8,
        REPOSITORY_ID,
        "e" * 40,
        "merge",
        attempts,
        seconds,
        Pin(42, "f" * 64, NOW),
        True,
    )


def _store(tmp_path, receipt=None):
    store = SQLiteOwnerState(tmp_path / "synthetic.db")
    r = receipt or _receipt()
    store.pin(replace(r, pinned_for_effect=False), NOW)
    return store, r


def test_pin_immutable_and_unverified_receipt_blocks(tmp_path):
    store, r = _store(tmp_path)
    with pytest.raises(StateBlocked):
        store.reserve(replace(r, pinned_for_effect=False), HEAD, "merge", NOW, 10)
    with pytest.raises(StateBlocked):
        store.pin(replace(r, requirement_digest="a" * 64), NOW)
    with pytest.raises(StateBlocked):
        store.reserve(replace(r, max_attempts=3), HEAD, "merge", NOW, 10)
    with pytest.raises(StateBlocked):
        store.reserve(r, HEAD, "release", NOW, 10)
    assert store.reserve(r, HEAD, "merge", NOW, 10).attempt == 1


def test_concurrent_duplicate_reservations_and_claims(tmp_path):
    store, r = _store(tmp_path)

    def reserve():
        try:
            return store.reserve(r, HEAD, "merge", NOW, 10)
        except StateBlocked:
            return None

    with ThreadPoolExecutor(max_workers=8) as pool:
        leases = [v for v in pool.map(lambda _: reserve(), range(8)) if v is not None]
    assert len(leases) == 1

    def claim():
        try:
            store.claim(r, leases[0], NOW)
            return True
        except StateBlocked:
            return False

    with ThreadPoolExecutor(max_workers=8) as pool:
        assert sum(pool.map(lambda _: claim(), range(8))) == 1


def test_revocation_tombstone_and_expiry(tmp_path):
    store, r = _store(tmp_path)
    lease = store.reserve(r, HEAD, "merge", NOW, 10)
    store.revoke(r.pin.comment_id, NOW)
    with pytest.raises(StateBlocked):
        store.claim(r, lease, NOW)
    with pytest.raises(StateBlocked):
        store.pin(r, NOW)
    restarted = SQLiteOwnerState(store.path)
    with pytest.raises(StateBlocked):
        restarted.reserve(r, HEAD, "merge", NOW, 10)
    expired = replace(r, pin=replace(r.pin, comment_id=43))
    store.pin(expired, NOW)
    with pytest.raises(StateBlocked):
        store.reserve(expired, HEAD, "merge", expired.scope.expires_at, 10)


def test_revocation_before_pin_is_permanent(tmp_path):
    store = SQLiteOwnerState(tmp_path / "local.db")
    r = _receipt()
    store.revoke(r.pin.comment_id, NOW)
    with pytest.raises(StateBlocked):
        store.pin(r, NOW)


def test_ambiguous_reconcile_before_retry_and_candidate_pinned(tmp_path):
    store, r = _store(tmp_path)
    first = store.reserve(r, HEAD, "merge", NOW, 10)
    store.claim(r, first, NOW)
    store.mark_ambiguous(first, NOW)
    with pytest.raises(StateBlocked):
        store.reserve(r, HEAD, "merge", NOW, 10)
    with pytest.raises(StateBlocked):
        store.reconcile(first, NOW, "NOT_APPLIED", PROOF)
    later = NOW + timedelta(seconds=10)
    with pytest.raises(StateBlocked):
        store.reconcile(first, later, "NOT_APPLIED", "invalid")
    store.reconcile(first, later, "NOT_APPLIED", PROOF)
    with pytest.raises(StateBlocked):
        store.reserve(r, "f" * 40, "merge", later, 10)
    second = store.reserve(r, HEAD, "merge", later, 10)
    assert second.attempt == 2 and second.idempotency_key == first.idempotency_key
    store.claim(r, second, later)
    store.reconcile(second, later, "APPLIED", PROOF)
    with pytest.raises(StateBlocked):
        store.reserve(r, HEAD, "merge", later, 10)
    with pytest.raises(StateBlocked):
        store.reconcile(second, later, "NOT_APPLIED", PROOF)


def test_expired_lease_never_claims_or_blind_retries(tmp_path):
    store, r = _store(tmp_path)
    lease = store.reserve(r, HEAD, "merge", NOW, 10)
    later = NOW + timedelta(seconds=10)
    with pytest.raises(StateBlocked):
        store.claim(r, lease, later)
    with pytest.raises(StateBlocked):
        store.reserve(r, HEAD, "merge", later, 10)
    store.reconcile(lease, later, "NOT_APPLIED", PROOF)
    assert store.reserve(r, HEAD, "merge", later, 10).attempt == 2


def test_atomic_attempt_runtime_free_caps(tmp_path):
    store, r = _store(tmp_path, _receipt(attempts=2, seconds=10))
    for spend in [1, -1, True, 0.0]:
        with pytest.raises(StateBlocked):
            store.reserve(r, HEAD, "merge", NOW, 1, spend)
    with pytest.raises(StateBlocked):
        store.reserve(r, HEAD, "merge", NOW, 11)
    lease = store.reserve(r, HEAD, "merge", NOW, 7)
    later = NOW + timedelta(seconds=7)
    store.reconcile(lease, later, "NOT_APPLIED", PROOF)
    with pytest.raises(StateBlocked):
        store.reserve(r, HEAD, "merge", later, 4)
    lease = store.reserve(r, HEAD, "merge", later, 3)
    end = later + timedelta(seconds=3)
    store.reconcile(lease, end, "NOT_APPLIED", PROOF)
    with pytest.raises(StateBlocked):
        store.reserve(r, HEAD, "merge", end, 1)


def test_tampered_lease_and_backward_clock_block(tmp_path):
    store, r = _store(tmp_path)
    later = NOW + timedelta(seconds=5)
    lease = store.reserve(r, HEAD, "merge", later, 10)
    with pytest.raises(StateBlocked):
        store.claim(r, lease, NOW)
    with pytest.raises(StateBlocked):
        store.claim(r, replace(lease, candidate_sha="f" * 40), later)
    store.claim(r, lease, later)


def test_new_receipt_cannot_duplicate_native_candidate_operation(tmp_path):
    store, r = _store(tmp_path)
    lease = store.reserve(r, HEAD, "merge", NOW, 10)
    store.claim(r, lease, NOW)
    store.reconcile(lease, NOW, "APPLIED", PROOF)
    replacement = replace(r, pin=replace(r.pin, comment_id=43, body_digest="1" * 64))
    store.pin(replacement, NOW)
    with pytest.raises(StateBlocked):
        store.reserve(replacement, HEAD, "merge", NOW, 10)
